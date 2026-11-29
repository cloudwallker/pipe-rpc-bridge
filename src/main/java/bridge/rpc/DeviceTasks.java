package bridge.rpc;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.node.ObjectNode;

import java.io.IOException;
import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.security.NoSuchAlgorithmException;
import java.time.Duration;
import java.util.ArrayDeque;
import java.util.Arrays;
import java.util.HashSet;
import java.util.LinkedHashMap;
import java.util.Set;
import java.util.concurrent.ExecutionException;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.TimeoutException;
import java.util.function.Supplier;

import static bridge.rpc.ControlHttp.JSON;

/** Owns the text tasks of one registered device in a single endpoint epoch. */
final class DeviceTasks implements AutoCloseable {
    private static final int RETAINED_TASKS = 32;
    private static final int IDS_PER_EPOCH = 4096;
    private static final int EVENT_WINDOW = 128;
    private static final int PAGE_SIZE = 16;
    private static final int CHUNK_SIZE = 256;
    private static final int OUTPUT_LIMIT = 8192;
    private static final Duration TASK_TIMEOUT = Duration.ofMinutes(2);
    private static final Duration START_TIMEOUT = Duration.ofSeconds(12);
    private static final Duration CANCEL_TIMEOUT = Duration.ofSeconds(5);
    private static final Duration POLL = Duration.ofMillis(150);

    static final class Problem extends RuntimeException {
        private final int status;

        Problem(int status, String reason) {
            super(reason);
            this.status = status;
        }

        int status() { return status; }
    }

    private record Entry(long seq, String kind, String text) {}
    private record Key(String owner, String id) {}
    private record Outcome(String state, String text, String error) {
        static Outcome cancelled() { return new Outcome("cancelled", null, null); }
        static Outcome failed(String error) { return new Outcome("failed", null, error); }
        static Outcome unknown(String error) { return new Outcome("unknown", null, error); }
    }

    private static final class Task {
        final Key key;
        final byte[] promptHash;
        final ArrayDeque<Entry> entries = new ArrayDeque<>();
        final long deadline = System.nanoTime() + TASK_TIMEOUT.toNanos();
        long seq;
        String state = "queued";
        Outcome outcome;
        volatile boolean cancelling;

        Task(Key key, byte[] promptHash) {
            this.key = key;
            this.promptHash = promptHash;
            append("queued", null);
        }

        void append(String kind, String text) {
            if (entries.size() == EVENT_WINDOW) entries.removeFirst();
            entries.addLast(new Entry(++seq, kind, text));
        }
    }

    private final String device;
    private final String epoch;
    private final Supplier<ProcessBuilder> factory;
    private final LinkedHashMap<Key, Task> recent = new LinkedHashMap<>();
    private final Set<Key> usedIds = new HashSet<>();
    private Task active;
    private Thread worker;
    private boolean closed;

    DeviceTasks(String device, String epoch, Supplier<ProcessBuilder> factory) {
        this.device = device;
        this.epoch = epoch;
        this.factory = factory;
    }

    synchronized JsonNode submit(String owner, String taskId, String prompt) {
        if (!TaskHttp.validPrompt(prompt)) throw new Problem(400, "invalid prompt");
        if (closed) throw new Problem(503, "task service closed");
        byte[] hash = hash(prompt);
        Key key = new Key(owner, taskId);
        Task existing = recent.get(key);
        if (existing != null) {
            if (!Arrays.equals(hash, existing.promptHash)) throw new Problem(409, "task ID already used");
            return snapshot(existing);
        }
        if (usedIds.contains(key)) throw new Problem(410, "task expired");
        if (active != null) throw new Problem(429, "device already running a task");
        if (usedIds.size() == IDS_PER_EPOCH) throw new Problem(429, "device task ID capacity reached");
        if (recent.size() == RETAINED_TASKS) recent.remove(recent.keySet().iterator().next());

        Task task = new Task(key, hash);
        recent.put(key, task);
        usedIds.add(key);
        active = task;
        worker = new Thread(() -> run(task, prompt), "pi-device-task");
        worker.setDaemon(true);
        worker.start();
        return snapshot(task);
    }

    private static byte[] hash(String value) {
        try {
            return MessageDigest.getInstance("SHA-256").digest(value.getBytes(StandardCharsets.UTF_8));
        } catch (NoSuchAlgorithmException impossible) {
            throw new AssertionError(impossible);
        }
    }

    private Task lookup(String owner, String id) {
        Key key = new Key(owner, id);
        Task task = recent.get(key);
        if (task != null) return task;
        if (usedIds.contains(key)) throw new Problem(410, "task expired");
        throw new Problem(404, "unknown task");
    }

    private ObjectNode snapshot(Task task) {
        return JSON.createObjectNode().put("device", device).put("session", epoch)
                .put("owner", task.key.owner()).put("task", task.key.id()).put("state", task.state);
    }

    synchronized JsonNode events(String owner, String id, long after) {
        Task task = lookup(owner, id);
        if (after < 0 || after > task.seq) throw new Problem(400, "invalid event cursor");
        long first = task.entries.getFirst().seq();
        ObjectNode page = snapshot(task);
        var rows = page.putArray("events");
        long next = after;
        for (Entry entry : task.entries) {
            if (entry.seq() <= after) continue;
            var item = rows.addObject().put("seq", entry.seq()).put("kind", entry.kind());
            if (entry.text() != null) item.put("text", entry.text());
            next = entry.seq();
            if (rows.size() == PAGE_SIZE) break;
        }
        return page.put("first", first).put("lost", after < first - 1)
                .put("next", next).put("more", next < task.seq);
    }

    synchronized JsonNode result(String owner, String id) {
        Task task = lookup(owner, id);
        ObjectNode result = snapshot(task);
        if (task.outcome != null) {
            if (task.outcome.text() != null) result.put("text", task.outcome.text());
            if (task.outcome.error() != null) result.put("error", task.outcome.error());
        }
        return result;
    }

    synchronized JsonNode cancel(String owner, String id) {
        Task task = lookup(owner, id);
        if (task == active && !task.cancelling) {
            task.cancelling = true;
            task.append("cancelling", null);
        }
        return snapshot(task);
    }

    synchronized boolean busy() { return active != null; }

    @Override
    public void close() {
        Thread thread;
        synchronized (this) {
            closed = true;
            thread = worker;
        }
        if (thread != null) {
            thread.interrupt();
            try {
                thread.join(3000);
            } catch (InterruptedException interrupted) {
                Thread.currentThread().interrupt();
            }
        }
    }

    private void run(Task task, String prompt) {
        Outcome outcome = Outcome.failed("launch_failed");
        PiRpcSession session = null;
        try {
            if (task.cancelling) {
                outcome = Outcome.cancelled();
            } else {
                session = new PiRpcSession(factory.get());
                outcome = execute(task, session, prompt);
            }
        } catch (TimeoutException timeout) {
            outcome = Outcome.unknown("task_timeout");
        } catch (IOException | ExecutionException | InterruptedException | RuntimeException failure) {
            if (session != null) outcome = Outcome.unknown("pi_unavailable");
        } finally {
            if (session != null) {
                try {
                    session.close();
                } catch (IOException cleanup) {
                    // Retain Pi's observed terminal result. Refuse further launches if reap was unconfirmed.
                    synchronized (this) { closed = true; }
                }
            }
            synchronized (this) {
                task.outcome = outcome;
                task.state = outcome.state();
                task.append(task.state, null);
                active = null;
                worker = null;
            }
        }
    }

    private Outcome execute(Task task, PiRpcSession session, String prompt)
            throws IOException, ExecutionException, TimeoutException, InterruptedException {
        if (Thread.interrupted()) throw new InterruptedException();
        if (task.cancelling) return Outcome.cancelled();
        var start = session.request(JSON.createObjectNode().put("type", "prompt").put("message", prompt));
        long startDeadline = System.nanoTime() + START_TIMEOUT.toNanos();
        long deadline = task.deadline;
        boolean abortSent = false;
        boolean assistant = false;
        String pendingSurrogate = "";
        int streamed = 0;
        Outcome lastMessage = null;
        while (true) {
            if (Thread.interrupted()) throw new InterruptedException();
            if (task.cancelling && !abortSent) {
                session.request(JSON.createObjectNode().put("type", "abort"));
                abortSent = true;
                deadline = Math.min(deadline, System.nanoTime() + CANCEL_TIMEOUT.toNanos());
            }
            long waitUntil = start != null && !abortSent ? Math.min(deadline, startDeadline) : deadline;
            long remaining = waitUntil - System.nanoTime();
            if (remaining <= 0) throw new TimeoutException();
            // While starting, poll both the receipt and cancellation. Once abort is sent,
            // Pi's settlement is authoritative even if the prompt receipt was lost.
            if (start != null && (!abortSent || start.isDone())) {
                JsonNode ack;
                try {
                    ack = start.get(Math.min(remaining, POLL.toNanos()), TimeUnit.NANOSECONDS);
                } catch (TimeoutException pending) {
                    continue;
                } catch (ExecutionException disconnected) {
                    if (!abortSent) throw disconnected;
                    start = null;
                    continue; // Consume any settlement already queued before EOF.
                }
                if (!ack.path("success").asBoolean()) return Outcome.failed("prompt_rejected");
                if (!"started".equals(ack.at("/data/disposition").textValue())) {
                    return Outcome.unknown("unsupported_response");
                }
                start = null;
                synchronized (this) {
                    task.state = "running";
                    task.append("running", null);
                }
                continue;
            }
            JsonNode event;
            try {
                event = session.nextEvent(Duration.ofNanos(Math.min(remaining, POLL.toNanos())));
            } catch (TimeoutException idle) {
                continue;
            }
            JsonNode message = event.path("message");
            switch (event.path("type").asText()) {
                case "message_start" -> {
                    assistant = "assistant".equals(message.path("role").textValue());
                    pendingSurrogate = "";
                    if (assistant) lastMessage = null;
                }
                case "message_update" -> {
                    JsonNode update = event.path("assistantMessageEvent");
                    if (assistant && "text_delta".equals(update.path("type").textValue())) {
                        String delta = update.path("delta").textValue();
                        if (delta == null) return Outcome.unknown("invalid_completion");
                        if (delta.length() > OUTPUT_LIMIT - streamed) return Outcome.failed("output_limit");
                        streamed += delta.length();
                        // A provider may split a UTF-16 pair across consecutive JSON strings.
                        String text = pendingSurrogate + delta;
                        int end = text.length();
                        if (end > 0 && Character.isHighSurrogate(text.charAt(end - 1))) end--;
                        pendingSurrogate = text.substring(end);
                        String complete = text.substring(0, end);
                        if (!validUnicode(complete)) return Outcome.unknown("invalid_completion");
                        appendText(task, complete);
                    }
                }
                case "message_end" -> {
                    if ("assistant".equals(message.path("role").textValue())) lastMessage = finalMessage(message);
                    assistant = false;
                }
                case "agent_settled" -> {
                    if (!event.path("aborted").isBoolean()) return Outcome.unknown("invalid_completion");
                    if (event.get("aborted").booleanValue()) return Outcome.cancelled();
                    return lastMessage != null ? lastMessage : Outcome.unknown("invalid_completion");
                }
                default -> { /* Only public text deltas and the settled result leave the device. */ }
            }
        }
    }

    private synchronized void appendText(Task task, String text) {
        for (int start = 0; start < text.length();) {
            int end = Math.min(start + CHUNK_SIZE, text.length());
            if (end < text.length() && Character.isHighSurrogate(text.charAt(end - 1))) end--;
            task.append("text", text.substring(start, end));
            start = end;
        }
    }

    private static Outcome finalMessage(JsonNode message) {
        String reason = message.path("stopReason").asText();
        if ("aborted".equals(reason)) return Outcome.cancelled();
        if ("error".equals(reason)) return Outcome.failed("model_error");
        if ("length".equals(reason)) return Outcome.failed("output_limit");
        if (!"stop".equals(reason)) return Outcome.failed("unsupported_response");
        if (!message.path("content").isArray()) return Outcome.unknown("invalid_completion");
        var result = new StringBuilder();
        boolean hasText = false;
        for (JsonNode block : message.get("content")) {
            if (!"text".equals(block.path("type").textValue())) continue;
            String part = block.path("text").textValue();
            if (part == null) return Outcome.unknown("invalid_completion");
            if (part.length() > OUTPUT_LIMIT - result.length()) return Outcome.failed("output_limit");
            result.append(part);
            hasText = true;
        }
        if (!hasText) return Outcome.failed("unsupported_response");
        String text = result.toString();
        return validUnicode(text) ? new Outcome("succeeded", text, null) : Outcome.unknown("invalid_completion");
    }

    private static boolean validUnicode(String text) {
        return text.codePoints().noneMatch(c -> c >= 0xd800 && c <= 0xdfff);
    }
}
