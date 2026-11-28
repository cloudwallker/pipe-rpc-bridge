import bridge.rpc.PiRpcSession;
import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.node.JsonNodeFactory;
import com.fasterxml.jackson.databind.node.ObjectNode;

import java.io.IOException;
import java.time.Duration;
import java.util.ArrayList;
import java.util.HashSet;
import java.util.List;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.ExecutionException;
import java.util.concurrent.Executors;
import java.util.concurrent.Future;
import java.util.concurrent.TimeUnit;

public final class SessionChecks {
    private static ObjectNode query() {
        return JsonNodeFactory.instance.objectNode().put("type", "get_state");
    }

    private static PiRpcSession start(String mode) throws IOException {
        return new PiRpcSession(new ProcessBuilder("python3", "tests/session_checks.py", "--worker", mode));
    }

    private static void require(boolean ok, String reason) {
        if (!ok) throw new AssertionError(reason);
    }

    private static void failed(Future<JsonNode> future, String reason) throws Exception {
        try {
            future.get(3, TimeUnit.SECONDS);
            throw new AssertionError("unexpected success");
        } catch (ExecutionException e) {
            require(e.getCause() instanceof IOException && e.getCause().getMessage().contains(reason),
                    "expected " + reason + ", got " + e.getCause());
        }
    }

    private static List<JsonNode> callTogether(PiRpcSession session, List<ObjectNode> commands) throws Exception {
        var callers = Executors.newFixedThreadPool(commands.size());
        var ready = new CountDownLatch(commands.size());
        var start = new CountDownLatch(1);
        var calls = new ArrayList<Future<JsonNode>>();
        try {
            for (ObjectNode command : commands) {
                calls.add(callers.submit(() -> {
                    ready.countDown();
                    start.await();
                    return session.request(command).get(10, TimeUnit.SECONDS);
                }));
            }
            require(ready.await(3, TimeUnit.SECONDS), "callers did not reach barrier");
            start.countDown();
            var replies = new ArrayList<JsonNode>();
            var ids = new HashSet<String>();
            for (Future<JsonNode> call : calls) {
                JsonNode reply = call.get(12, TimeUnit.SECONDS);
                require(reply.get("success").booleanValue(), "Pi rejected concurrent query");
                require(ids.add(reply.get("id").textValue()), "duplicate response id");
                replies.add(reply);
            }
            return replies;
        } finally {
            callers.shutdownNow();
        }
    }

    private static void reverseOrder() throws Exception {
        try (var session = start("reverse")) {
            var commands = new ArrayList<ObjectNode>();
            for (int i = 0; i < 8; i++) commands.add(query().put("probe", i));
            List<JsonNode> replies = callTogether(session, commands);
            String[] arrival = new String[8];
            for (int i = 0; i < replies.size(); i++) {
                JsonNode response = replies.get(i);
                require(response.at("/data/probe").intValue() == i, "reply delivered to wrong caller");
                arrival[response.at("/data/arrival").intValue()] = response.path("id").textValue();
            }
            for (int i = 0; i < replies.size(); i++) {
                JsonNode event = session.nextEvent(Duration.ofSeconds(2));
                require(event.path("sequence").intValue() == i, "events out of order");
                require(arrival[7 - i].equals(event.path("responseId").textValue()), "responses not reversed");
            }
            session.finish(Duration.ofSeconds(2));
            require(ProcessHandle.of(session.pid()).isEmpty(), "child still alive");
        }
        System.out.println("PASS eight concurrent callers, one child, reverse responses and interleaved events");
    }

    private static void realPi(String executable) throws Exception {
        var builder = new ProcessBuilder(executable, "--mode", "rpc", "--no-session", "--offline",
                "--no-tools", "--no-mcp", "--no-extensions", "--no-skills", "--no-prompt-templates",
                "--no-context-files", "--no-approve");
        try (var session = new PiRpcSession(builder)) {
            var commands = new ArrayList<ObjectNode>();
            for (int i = 0; i < 8; i++) {
                commands.add(JsonNodeFactory.instance.objectNode().put("type", i % 2 == 0 ? "get_state" : "get_messages"));
            }
            var sessions = new HashSet<String>();
            List<JsonNode> replies = callTogether(session, commands);
            for (int i = 0; i < replies.size(); i++) {
                JsonNode data = replies.get(i).path("data");
                if (i % 2 == 0) {
                    require(data.path("isStreaming").isBoolean() && !data.get("isStreaming").booleanValue(), "expected idle state");
                    String sessionId = data.path("sessionId").textValue();
                    require(sessionId != null && !sessionId.isEmpty(), "missing session id");
                    sessions.add(sessionId);
                } else {
                    require(data.path("messages").isArray() && data.get("messages").isEmpty(), "expected empty history");
                }
            }
            require(sessions.size() == 1, "state queries did not identify the same Pi session");
            session.finish(Duration.ofSeconds(3));
            require(ProcessHandle.of(session.pid()).isEmpty(), "Pi still alive");
        }
        System.out.println("PASS real-pi-single-session: 8 caller threads, 8 unique replies, one session id");
    }

    public static void main(String[] args) throws Exception {
        if (args.length == 1) {
            realPi(args[0]);
            return;
        }
        reverseOrder();
        try (var session = start("disconnect")) {
            List<Future<JsonNode>> replies = new ArrayList<>();
            for (int i = 0; i < 4; i++) replies.add(session.request(query()));
            for (var reply : replies) failed(reply, "stdout EOF");
        }
        System.out.println("PASS disconnect fails all four in-flight requests");
        try (var session = start("overflow")) {
            failed(session.request(query()), "event buffer full");
        }
        System.out.println("PASS bounded backlog reports slow event consumer");
        var replies = new ArrayList<Future<JsonNode>>();
        long pid;
        try (var session = start("blocked-stdin")) {
            pid = session.pid();
            ObjectNode frame = query().put("padding", "x".repeat(96 * 1024));
            for (int i = 0; i < PiRpcSession.MAX_PENDING; i++) replies.add(session.request(frame));
            try {
                session.request(query());
                throw new AssertionError("accepted request beyond capacity");
            } catch (IOException expected) {
                require(expected.getMessage().contains("pending request limit"), "unexpected admission error");
            }
        }
        for (var reply : replies) failed(reply, "session closed");
        require(ProcessHandle.of(pid).isEmpty(), "blocked child still alive");
        System.out.println("PASS bounded admission and close while child does not read stdin");
    }
}
