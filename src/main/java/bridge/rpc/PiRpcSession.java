package bridge.rpc;

import com.fasterxml.jackson.core.JsonProcessingException;
import com.fasterxml.jackson.databind.DeserializationFeature;
import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import com.fasterxml.jackson.databind.node.ObjectNode;

import java.io.BufferedReader;
import java.io.IOException;
import java.io.InputStreamReader;
import java.io.OutputStream;
import java.nio.charset.CharacterCodingException;
import java.nio.charset.StandardCharsets;
import java.time.Duration;
import java.util.ArrayDeque;
import java.util.HashMap;
import java.util.Map;
import java.util.concurrent.CompletableFuture;
import java.util.concurrent.ExecutionException;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import java.util.concurrent.Future;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.TimeoutException;

/** Full-duplex JSONL transport for a single owned Pi process. */
public final class PiRpcSession implements AutoCloseable {
    private static final ObjectMapper JSON = new ObjectMapper()
            .enable(DeserializationFeature.FAIL_ON_TRAILING_TOKENS);
    public static final int MAX_PENDING = 32;
    public static final int MAX_EVENTS = 128;
    private static final int MAX_RECORD_CHARS = 256 * 1024;

    private final Process child;
    private final ExecutorService io;
    private final Map<String, Reply> pending = new HashMap<>();
    private final ArrayDeque<String> outbound = new ArrayDeque<>();
    private final ArrayDeque<JsonNode> events = new ArrayDeque<>();
    private long nextId;
    private long eventCount;
    private volatile long stderrBytes;
    private boolean accepting = true;
    private boolean endInput;
    private boolean stdoutEnded;
    private IOException failure;

    public PiRpcSession(ProcessBuilder builder) throws IOException {
        if (builder.redirectInput() != ProcessBuilder.Redirect.PIPE
                || builder.redirectOutput() != ProcessBuilder.Redirect.PIPE
                || builder.redirectError() != ProcessBuilder.Redirect.PIPE || builder.redirectErrorStream()) {
            throw new IllegalArgumentException("Pi RPC requires three separate pipes");
        }
        child = builder.start();
        io = Executors.newFixedThreadPool(3, task -> {
            var thread = new Thread(task, "pi-rpc-" + child.pid());
            thread.setDaemon(true);
            return thread;
        });
        io.execute(this::readStderr);
        io.execute(this::readStdout);
        io.execute(this::writeStdin);
        io.shutdown(); // finish() can now await all three workers.
    }

    public long pid() { return child.pid(); }
    public synchronized long eventCount() { return eventCount; }
    public long stderrBytes() { return stderrBytes; }

    /** Enqueues a command once. The returned future resolves to its entire response record. */
    public synchronized Future<JsonNode> request(ObjectNode command) throws IOException {
        checkFailure();
        if (!accepting) throw new IOException("session closed to new requests");
        if (pending.size() >= MAX_PENDING || outbound.size() >= MAX_PENDING) {
            throw new IOException("Pi RPC pending request limit reached");
        }
        JsonNode type = command.path("type");
        if (!type.isTextual() || type.textValue().isEmpty() || command.has("id")) {
            throw new IllegalArgumentException("command requires a type and no caller-supplied id");
        }
        String id = Long.toString(++nextId);
        String frame = JSON.writeValueAsString(command.deepCopy().put("id", id));
        if (frame.length() > MAX_RECORD_CHARS) throw new IOException("outgoing Pi RPC record too large");
        var reply = new Reply(type.textValue(), new CompletableFuture<>());
        pending.put(id, reply);
        outbound.addLast(frame);
        notifyAll();
        return reply;
    }

    /** Events retain wire order. A full event buffer fails the session explicitly. */
    public synchronized JsonNode nextEvent(Duration timeout) throws IOException, InterruptedException, TimeoutException {
        long until = deadline(timeout);
        while (events.isEmpty()) {
            checkFailure();
            if (stdoutEnded) throw new IOException("Pi RPC event stream closed");
            TimeUnit.NANOSECONDS.timedWait(this, remaining(until));
        }
        return events.removeFirst();
    }

    /** Waits for outstanding responses, sends stdin EOF, and drains the child's pipes and exit status. */
    public void finish(Duration timeout) throws IOException, InterruptedException, TimeoutException {
        long until = deadline(timeout);
        synchronized (this) {
            accepting = false;
            while (!pending.isEmpty() && failure == null) {
                TimeUnit.NANOSECONDS.timedWait(this, remaining(until));
            }
            checkFailure();
            endInput = true;
            notifyAll();
        }
        if (!child.waitFor(remaining(until), TimeUnit.NANOSECONDS)
                || !io.awaitTermination(remaining(until), TimeUnit.NANOSECONDS)) {
            throw new TimeoutException("Pi RPC shutdown timed out");
        }
        synchronized (this) { checkFailure(); }
        if (child.exitValue() != 0) throw new IOException("child exited with status " + child.exitValue());
    }

    @Override
    public void close() throws IOException {
        fail(new IOException("Pi RPC session closed"));
        try {
            if (child.isAlive()) {
                child.toHandle().destroy();
                if (!child.waitFor(500, TimeUnit.MILLISECONDS)) {
                    child.toHandle().destroyForcibly();
                    if (!child.waitFor(1, TimeUnit.SECONDS)) throw new IOException("could not reap child pid=" + pid());
                }
            }
        } catch (InterruptedException error) {
            child.toHandle().destroyForcibly();
            Thread.currentThread().interrupt();
            throw new IOException("interrupted during Pi RPC shutdown", error);
        } finally {
            io.shutdownNow();
        }
    }

    private void readStderr() {
        try (var stream = child.getErrorStream()) {
            stderrBytes = stream.transferTo(OutputStream.nullOutputStream());
        } catch (IOException error) { fail(error); }
    }

    private void writeStdin() {
        try (var writer = child.outputWriter(StandardCharsets.UTF_8)) {
            for (;;) {
                String frame;
                synchronized (this) {
                    while (outbound.isEmpty() && !endInput) wait();
                    if (outbound.isEmpty()) return;
                    frame = outbound.removeFirst();
                }
                writer.write(frame);
                writer.write('\n');
                writer.flush();
            }
        } catch (InterruptedException error) {
            Thread.currentThread().interrupt();
            fail(new IOException("Pi RPC writer interrupted", error));
        } catch (IOException error) { fail(error); }
    }

    private void readStdout() {
        var decoder = StandardCharsets.UTF_8.newDecoder();
        try (var stdout = new BufferedReader(new InputStreamReader(child.getInputStream(), decoder))) {
            String line;
            while ((line = readLine(stdout)) != null) {
                dispatch(JSON.readTree(line));
            }
            boolean exited = child.waitFor(300, TimeUnit.MILLISECONDS);
            synchronized (this) {
                stdoutEnded = true;
                accepting = false;
                endInput = true;
                if (!pending.isEmpty()) {
                    String status = exited ? "child exit=" + child.exitValue() : "child still running";
                    fail(new IOException("stdout EOF; " + status));
                }
                notifyAll();
            }
        } catch (CharacterCodingException error) {
            fail(new IOException("invalid UTF-8 on stdout", error));
        } catch (JsonProcessingException error) {
            fail(new IOException("invalid JSON on stdout", error));
        } catch (InterruptedException error) {
            Thread.currentThread().interrupt();
            fail(new IOException("Pi RPC reader interrupted", error));
        } catch (IOException error) { fail(error); }
    }

    private synchronized void dispatch(JsonNode record) throws IOException {
        if (record == null || !record.isObject() || !record.path("type").isTextual()) {
            throw new IOException("invalid Pi RPC record on stdout");
        }
        if (!"response".equals(record.get("type").textValue())) {
            eventCount++;
            if (events.size() >= MAX_EVENTS) throw new IOException("Pi RPC event buffer full");
            events.addLast(record);
            notifyAll();
            return;
        }
        String id = record.path("id").textValue();
        Reply reply = pending.get(id);
        if (reply == null) throw new IOException("unexpected Pi RPC response id");
        if (!reply.command.equals(record.path("command").textValue())) {
            throw new IOException("unexpected Pi RPC response command for " + reply.command);
        }
        if (!record.path("success").isBoolean()) throw new IOException("invalid success field for " + reply.command);
        pending.remove(id);
        reply.value.complete(record);
        notifyAll();
    }

    private static String readLine(BufferedReader stdout) throws IOException {
        var line = new StringBuilder();
        for (int ch; (ch = stdout.read()) != '\n'; ) {
            if (ch == -1) {
                if (line.length() != 0) throw new IOException("truncated Pi RPC record at stdout EOF");
                return null;
            }
            if (line.length() >= MAX_RECORD_CHARS) throw new IOException("Pi RPC record exceeded " + MAX_RECORD_CHARS + " characters");
            line.append((char) ch);
        }
        return line.toString();
    }

    private synchronized void fail(IOException error) {
        if (failure != null) return;
        failure = error;
        accepting = false;
        endInput = true;
        outbound.clear();
        for (Reply reply : pending.values()) reply.value.completeExceptionally(error);
        pending.clear();
        notifyAll();
    }

    private void checkFailure() throws IOException {
        if (failure != null) throw failure;
    }

    private static long deadline(Duration timeout) {
        if (timeout.isNegative()) throw new IllegalArgumentException("negative timeout");
        return System.nanoTime() + timeout.toNanos();
    }

    private static long remaining(long until) throws TimeoutException {
        long remaining = until - System.nanoTime();
        if (remaining <= 0) throw new TimeoutException("Pi RPC deadline elapsed");
        return remaining;
    }

    // Completion stays inside the reader. Local Future.cancel() cannot cancel a command already sent to Pi.
    private record Reply(String command, CompletableFuture<JsonNode> value) implements Future<JsonNode> {
        public boolean cancel(boolean interrupt) { return false; }
        public boolean isCancelled() { return false; }
        public boolean isDone() { return value.isDone(); }
        public JsonNode get() throws InterruptedException, ExecutionException { return value.get(); }
        public JsonNode get(long timeout, TimeUnit unit) throws InterruptedException, ExecutionException, TimeoutException {
            return value.get(timeout, unit);
        }
    }
}
