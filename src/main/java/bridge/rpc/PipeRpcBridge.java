package bridge.rpc;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.node.JsonNodeFactory;

import java.io.IOException;
import java.time.Duration;
import java.util.List;
import java.util.concurrent.ExecutionException;
import java.util.concurrent.Future;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.TimeoutException;

public final class PipeRpcBridge {
    public static void main(String[] args) {
        try {
            run(args);
        } catch (InterruptedException error) {
            Thread.currentThread().interrupt();
            System.err.println("interrupted");
            System.exit(1);
        } catch (Exception error) {
            System.err.println(error.getMessage());
            System.exit(1);
        }
    }

    private static void run(String[] args) throws Exception {
        boolean fixture = args.length == 2 && args[0].equals("--fixture");
        boolean pi = args.length == 2 && args[0].equals("--pi");
        if (!fixture && !pi) throw new IllegalArgumentException("usage: --pi <pi-executable> or --fixture <mode>");

        List<String> command = fixture ? List.of("python3", "worker.py", args[1]) : List.of(
                args[1], "--mode", "rpc", "--no-session", "--offline", "--no-tools", "--no-mcp",
                "--no-extensions", "--no-skills", "--no-prompt-templates", "--no-context-files", "--no-approve");
        try (var session = new PiRpcSession(new ProcessBuilder(command))) {
            System.err.println("child pid=" + session.pid());
            boolean shortTimeout = fixture && (args[1].equals("timeout") || args[1].equals("term-resistant"));
            long until = System.nanoTime() + TimeUnit.MILLISECONDS.toNanos(shortTimeout ? 1200 : 12000);
            Future<JsonNode> state = session.request(JsonNodeFactory.instance.objectNode().put("type", "get_state"));
            Future<JsonNode> history = session.request(JsonNodeFactory.instance.objectNode().put("type", "get_messages"));
            JsonNode streaming = data(state, until).path("isStreaming");
            if (!streaming.isBoolean()) throw new IOException("get_state omitted boolean isStreaming");
            JsonNode messages = data(history, until).path("messages");
            if (!messages.isArray()) throw new IOException("get_messages omitted messages array");
            session.finish(Duration.ofNanos(Math.max(0, until - System.nanoTime())));

            System.out.printf("get_state OK, isStreaming=%s%n", streaming.booleanValue());
            System.out.printf("get_messages OK, messages=%d%n", messages.size());
            System.out.printf("events skipped=%d%n", session.eventCount());
            System.out.printf("child exit=0, stderr bytes=%d%n", session.stderrBytes());
        } catch (TimeoutException error) {
            throw new IOException("session timed out waiting for Pi RPC", error);
        } catch (ExecutionException error) {
            throw new IOException(error.getCause().getMessage(), error.getCause());
        }
    }

    private static JsonNode data(Future<JsonNode> reply, long until)
            throws InterruptedException, ExecutionException, TimeoutException, IOException {
        JsonNode record = reply.get(Math.max(0, until - System.nanoTime()), TimeUnit.NANOSECONDS);
        if (!record.get("success").booleanValue()) {
            throw new IOException("Pi RPC command failed: " + record.get("command").textValue());
        }
        return record.path("data");
    }
}
