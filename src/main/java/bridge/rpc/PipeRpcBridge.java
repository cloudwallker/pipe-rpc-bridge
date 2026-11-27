package bridge.rpc;

import com.fasterxml.jackson.core.JsonProcessingException;
import com.fasterxml.jackson.databind.DeserializationFeature;
import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;

import java.io.BufferedReader;
import java.io.BufferedWriter;
import java.io.IOException;
import java.io.Writer;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.util.List;
import java.util.concurrent.ExecutionException;
import java.util.concurrent.Executors;
import java.util.concurrent.Future;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.TimeoutException;

public final class PipeRpcBridge {
    private static final ObjectMapper JSON = new ObjectMapper()
            .enable(DeserializationFeature.FAIL_ON_TRAILING_TOKENS);
    private static final int MAX_RECORD_CHARS = 256 * 1024;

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
        if (!fixture && !pi) {
            throw new IllegalArgumentException("usage: --pi <pi-executable> or --fixture <mode>");
        }

        List<String> command = fixture ? List.of("python3", "worker.py", args[1]) : List.of(
                args[1], "--mode", "rpc", "--no-session", "--offline", "--no-tools", "--no-mcp",
                "--no-extensions", "--no-skills", "--no-prompt-templates", "--no-context-files", "--no-approve");
        var builder = new ProcessBuilder(command);
        try (var diagnostics = new Diagnostics()) {
            builder.redirectError(diagnostics.file.toFile());
            Process child = builder.start();
            System.err.println("child pid=" + child.pid());

            var io = Executors.newSingleThreadExecutor(task -> {
                var thread = new Thread(task, "pi-rpc-stdio");
                thread.setDaemon(true);
                return thread;
            });
            try {
                Future<Snapshot> rpc = io.submit(() -> exchange(child));
                int deadlineMillis = fixture && args[1].equals("timeout") ? 1200 : 12000;
                Snapshot result = rpc.get(deadlineMillis, TimeUnit.MILLISECONDS);
                if (!child.waitFor(2, TimeUnit.SECONDS)) {
                    throw new IOException("child did not exit after stdin closed");
                }
                if (child.exitValue() != 0) {
                    throw new IOException("child exited with status " + child.exitValue());
                }
                System.out.printf("get_state OK, isStreaming=%s%n", result.streaming);
                System.out.printf("get_messages OK, messages=%d%n", result.messages);
                System.out.printf("events skipped=%d%n", result.events);
                System.out.printf("child exit=0, stderr bytes=%d%n", Files.size(diagnostics.file));
            } catch (TimeoutException error) {
                throw new IOException("session timed out waiting for Pi RPC", error);
            } catch (ExecutionException error) {
                throw new IOException(error.getCause().getMessage(), error.getCause());
            } finally {
                try {
                    stop(child);
                } finally {
                    io.shutdownNow();
                }
            }
        }
    }

    private static Snapshot exchange(Process child) throws IOException, InterruptedException {
        try (BufferedReader stdout = child.inputReader(StandardCharsets.UTF_8)) {
            Snapshot result;
            try (BufferedWriter stdin = child.outputWriter(StandardCharsets.UTF_8)) {
                result = query(stdin, new ReplyReader(child, stdout));
            }
            // Closing stdin requests shutdown. Keep reading until the child finishes writing.
            stdout.transferTo(Writer.nullWriter());
            return result;
        }
    }

    private static Snapshot query(BufferedWriter stdin, ReplyReader reader) throws IOException, InterruptedException {
        write(stdin, "1", "get_state");
        JsonNode streaming = reader.read("1", "get_state").path("isStreaming");
        if (!streaming.isBoolean()) {
            throw new IOException("get_state omitted boolean isStreaming");
        }

        write(stdin, "2", "get_messages");
        JsonNode messages = reader.read("2", "get_messages").path("messages");
        if (!messages.isArray()) {
            throw new IOException("get_messages omitted messages array");
        }
        return new Snapshot(streaming.booleanValue(), messages.size(), reader.events);
    }

    private static void write(Writer stdin, String id, String command) throws IOException {
        stdin.write(JSON.createObjectNode().put("id", id).put("type", command).toString());
        stdin.write('\n');
        stdin.flush();
    }

    private static void stop(Process child) throws IOException, InterruptedException {
        if (!child.isAlive()) {
            return;
        }
        child.destroy();
        try {
            if (!child.waitFor(500, TimeUnit.MILLISECONDS)) {
                child.destroyForcibly();
                if (!child.waitFor(1, TimeUnit.SECONDS)) {
                    throw new IOException("could not reap child pid=" + child.pid());
                }
            }
        } catch (InterruptedException error) {
            child.destroyForcibly();
            throw error;
        }
    }

    private record Snapshot(boolean streaming, int messages, int events) {}

    private static final class ReplyReader {
        private final Process child;
        private final BufferedReader stdout;
        private int events;

        private ReplyReader(Process child, BufferedReader stdout) {
            this.child = child;
            this.stdout = stdout;
        }

        private JsonNode read(String id, String command) throws IOException, InterruptedException {
            while (true) {
                JsonNode record;
                try {
                    record = JSON.readTree(readLine());
                } catch (JsonProcessingException error) {
                    throw new IOException("invalid JSON on stdout", error);
                }
                if (record == null || !record.isObject() || !record.path("type").isTextual()) {
                    throw new IOException("invalid Pi RPC record on stdout");
                }
                if (!record.path("type").asText().equals("response")) {
                    events++;
                    continue;
                }
                if (!record.path("id").isTextual() || !id.equals(record.path("id").asText())) {
                    throw new IOException("unexpected Pi RPC response id for " + command);
                }
                if (!command.equals(record.path("command").asText())) {
                    throw new IOException("unexpected Pi RPC response command for " + command);
                }
                if (!record.path("success").booleanValue()) {
                    throw new IOException("Pi RPC command failed: " + command);
                }
                return record.path("data");
            }
        }

        private String readLine() throws IOException, InterruptedException {
            var line = new StringBuilder();
            for (int value; (value = stdout.read()) != '\n'; ) {
                if (value == -1) {
                    String status = child.waitFor(300, TimeUnit.MILLISECONDS)
                            ? "child exit=" + child.exitValue() : "child still running";
                    throw new IOException("stdout EOF; " + status);
                }
                if (line.length() >= MAX_RECORD_CHARS) {
                    throw new IOException("Pi RPC record exceeded " + MAX_RECORD_CHARS + " characters");
                }
                line.append((char) value);
            }
            return line.toString();
        }
    }

    private static final class Diagnostics implements AutoCloseable {
        private final Path file = Files.createTempFile("pi-rpc-stderr-", ".log");

        private Diagnostics() throws IOException {}

        @Override
        public void close() throws IOException {
            Files.deleteIfExists(file);
        }
    }
}
