package bridge.rpc;

import com.fasterxml.jackson.databind.JsonNode;

import java.nio.file.Files;
import java.nio.file.Path;
import java.time.Duration;
import java.util.UUID;
import java.util.function.BooleanSupplier;
import java.util.function.Supplier;

public final class TaskEngineChecks {
    private static final String A = "account-a";
    private static final String B = "account-b";

    private static void check(boolean condition, String reason) {
        if (!condition) throw new AssertionError(reason);
    }

    private static void until(BooleanSupplier condition) throws InterruptedException {
        long deadline = System.nanoTime() + Duration.ofSeconds(9).toNanos();
        while (!condition.getAsBoolean()) {
            check(System.nanoTime() < deadline, "timed out");
            Thread.sleep(10);
        }
    }

    private static void problem(int code, Runnable request) {
        try {
            request.run();
        } catch (DeviceTasks.Problem error) {
            check(error.status() == code, "unexpected HTTP status " + error.status());
            return;
        }
        throw new AssertionError("expected HTTP " + code);
    }

    private static JsonNode complete(DeviceTasks tasks, String owner, String id, String prompt)
            throws InterruptedException {
        tasks.submit(owner, id, prompt);
        until(() -> !tasks.busy());
        return tasks.result(owner, id);
    }

    private static String freshId() { return UUID.randomUUID().toString(); }

    private static void checkOutcome(DeviceTasks tasks, String mode, String expectedState, String expectedCode)
            throws InterruptedException {
        String id = freshId();
        JsonNode result = complete(tasks, A, id, mode);
        check(expectedState.equals(result.path("state").asText()), mode + " state");
        check(expectedCode.equals(result.path("error").asText()), mode + " error");
        check(!result.has("text") && !result.toString().contains("internal-only"), "internal result leaked");
        check(!tasks.events(A, id, 0).toString().contains("internal-only"), "internal event leaked");
    }

    private static void cancellation(DeviceTasks tasks, Path root, String mode, String end)
            throws InterruptedException {
        String id = freshId();
        tasks.submit(A, id, mode);
        until(() -> Files.isRegularFile(root.resolve(mode + ".ready")));
        check(tasks.busy(), "expected running task");
        problem(429, () -> tasks.submit(B, freshId(), mode));
        problem(404, () -> tasks.cancel(B, id));
        tasks.cancel(A, id);
        tasks.cancel(A, id);
        if (mode.contains("start")) {
            long sent = System.nanoTime();
            until(() -> Files.isRegularFile(root.resolve(mode + ".received")));
            check(System.nanoTime() - sent < Duration.ofSeconds(3).toNanos(), "abort waited for prompt receipt");
        }
        until(() -> !tasks.busy());
        JsonNode result = tasks.result(A, id);
        check(end.equals(result.path("state").asText()), "unexpected cancellation outcome");
        if (end.equals("unknown")) check(result.path("error").asText().equals("task_timeout"), "wrong error");
        check(complete(tasks, B, freshId(), "next").path("text").asText().equals("next"), "device still busy");
    }

    private static void checkPages(DeviceTasks tasks) throws InterruptedException {
        String id = freshId();
        JsonNode result = complete(tasks, A, id, "ring");
        check(result.path("text").asText().equals("x".repeat(170)), "wrong complete result");
        JsonNode first = tasks.events(A, id, 0);
        check(first.path("lost").asBoolean() && first.path("first").asLong() > 1, "gap unreported");
        long seq = first.path("first").asLong() - 1;
        int count = 0;
        JsonNode page = first;
        while (true) {
            check(page.path("events").size() <= 16, "unbounded page");
            for (var entry : page.path("events")) {
                check(entry.path("seq").asLong() == ++seq, "out of order page");
                count++;
            }
            check(page.path("next").asLong() == seq, "bad resume cursor");
            if (!page.path("more").asBoolean()) break;
            page = tasks.events(A, id, seq);
            check(!page.path("lost").asBoolean(), "unexpected gap after resume");
        }
        check(count == 128, "wrong retained event count");
        check(tasks.events(A, id, seq).path("events").isEmpty(), "duplicate events");
        problem(400, () -> tasks.events(A, id, 1000));
        problem(400, () -> tasks.events(A, id, -1));
    }

    public static void main(String[] args) throws Exception {
        Path work = Path.of(args[0]);
        String worker = args[1];
        Supplier<ProcessBuilder> factory = () -> new ProcessBuilder("python3", worker, "--worker", work.toString());
        Path launches = work.resolve("launches");
        try (var tasks = new DeviceTasks("desk", freshId(), factory)) {
            if (args.length == 3 && args[2].equals("--deadline")) {
                String id = freshId();
                long start = System.nanoTime();
                tasks.submit(A, id, "never-settles");
                until(() -> Files.isRegularFile(work.resolve("waiting.pid")));
                long pid = Long.parseLong(Files.readString(work.resolve("waiting.pid")));
                var process = ProcessHandle.of(pid).orElseThrow();
                while (tasks.busy()) {
                    check(System.nanoTime() - start < Duration.ofSeconds(130).toNanos(), "task deadline missed");
                    Thread.sleep(100);
                }
                check(System.nanoTime() - start >= Duration.ofSeconds(119).toNanos(), "task timed out early");
                JsonNode result = tasks.result(A, id);
                check(result.path("state").asText().equals("unknown") && result.path("error").asText().equals("task_timeout"),
                        "wrong timeout outcome");
                check(!process.isAlive(), "timed out child still alive");
                System.out.println("PASS 120-second task deadline: unknown outcome, timed out child reaped");
                return;
            }
            String shared = freshId();
            JsonNode a = complete(tasks, A, shared, "text A");
            check(a.path("text").asText().equals("text A") && a.path("owner").asText().equals(A), "wrong owner");
            problem(404, () -> tasks.events(B, shared, 0));
            problem(404, () -> tasks.result(B, shared));
            problem(404, () -> tasks.cancel(B, shared));
            JsonNode b = complete(tasks, B, shared, "text B");
            check(b.path("text").asText().equals("text B") && b.path("owner").asText().equals(B), "wrong owner");
            check(tasks.result(A, shared).equals(a), "one owner overwrote another");
            tasks.submit(A, shared, "text A");
            problem(409, () -> tasks.submit(A, shared, "changed"));
            check(Files.readAllLines(launches).size() == 2, "unexpected replay");
            System.out.println("PASS one device and epoch: owner-scoped IDs, snapshots and duplicate submissions");

            checkOutcome(tasks, "error", "failed", "model_error");
            checkOutcome(tasks, "reject", "failed", "prompt_rejected");
            checkOutcome(tasks, "eof", "unknown", "pi_unavailable");
            System.out.println("PASS model error, rejected prompt and EOF before settlement without internal details");
            checkOutcome(tasks, "large", "failed", "output_limit");
            checkOutcome(tasks, "large-final", "failed", "output_limit");
            checkPages(tasks);
            String unicode = freshId();
            JsonNode finalText = complete(tasks, A, unicode, "unicode");
            String expected = "文".repeat(255) + "🚀" + "界".repeat(258);
            check(finalText.path("text").asText().equals(expected), "final Unicode text changed");
            StringBuilder streamed = new StringBuilder();
            for (var event : tasks.events(A, unicode, 0).path("events")) {
                if (!event.path("kind").asText().equals("text")) continue;
                String part = event.path("text").asText();
                check(part.length() <= 256 && part.codePoints().noneMatch(c -> c >= 0xd800 && c <= 0xdfff),
                        "split Unicode progress");
                streamed.append(part);
            }
            check(expected.contentEquals(streamed), "progress lost Unicode text");
            System.out.println("PASS bounded delta and result, explicit cursor gap and ordered 16-entry pages");

            cancellation(tasks, work, "hold", "cancelled");
            cancellation(tasks, work, "lost-abort", "unknown");
            check(Files.readAllLines(work.resolve("aborts")).size() == 2, "duplicate abort delivery");
            System.out.println("PASS confirmed cancel and missing settlement: one abort each and next task admitted");

            cancellation(tasks, work, "late-start", "cancelled");
            cancellation(tasks, work, "lost-start-settled", "cancelled");
            cancellation(tasks, work, "lost-start", "unknown");
            System.out.println("PASS cancel during startup: abort before receipt, settled with late or missing receipt, bounded unknown");

            for (int i = 0; i < 32; i++) complete(tasks, A, freshId(), "retention");
            int before = Files.readAllLines(launches).size();
            problem(410, () -> tasks.submit(A, shared, "text A"));
            problem(410, () -> tasks.result(B, shared));
            problem(404, () -> tasks.result("other", shared));
            check(Files.readAllLines(launches).size() == before && !tasks.busy(), "retired task replayed");
            System.out.println("PASS evicted results return 410 for their owner, never replay, other owner sees 404");
        }
        try (var tasks = new DeviceTasks("desk", freshId(), () -> new ProcessBuilder(work.resolve("missing").toString()))) {
            checkOutcome(tasks, "unused", "failed", "launch_failed");
            System.out.println("PASS unavailable task executable yields a bounded public failure");
        }
    }
}
