package bridge.rpc;

import com.fasterxml.jackson.databind.JsonNode;

import java.net.URI;
import java.net.http.HttpClient;
import java.net.http.HttpRequest;
import java.net.http.HttpResponse;
import java.nio.file.Files;
import java.nio.file.Path;
import java.time.Duration;
import java.util.ArrayList;
import java.util.List;
import java.util.UUID;
import java.util.concurrent.Future;
import java.util.concurrent.TimeUnit;

import static bridge.rpc.ControlHttp.JSON;

/** Exercises cancellation admission with a live HTTP endpoint and a controllable RPC peer. */
public final class DeviceAdmissionChecks {
    private static final HttpClient HTTP = HttpClient.newHttpClient();
    private static final Duration TIMEOUT = Duration.ofSeconds(8);

    private static void check(boolean condition, String message) {
        if (!condition) throw new AssertionError(message);
    }

    private static JsonNode request(URI uri, String method, String credential, int expectedStatus) throws Exception {
        var request = HttpRequest.newBuilder(uri).timeout(TIMEOUT)
                .header("Authorization", "Bearer " + credential)
                .method(method, HttpRequest.BodyPublishers.noBody()).build();
        var reply = HTTP.send(request, HttpResponse.BodyHandlers.ofByteArray());
        check(reply.statusCode() == expectedStatus, "expected HTTP " + expectedStatus + ", got " + reply.statusCode());
        return JSON.readTree(reply.body());
    }

    private static void fullQueue(PiRpcSession session, URI abort, String key, Path work) throws Exception {
        int capacity = PiRpcSession.MAX_PENDING;
        var pending = new ArrayList<Future<JsonNode>>(capacity);
        for (int i = 0; i < capacity; i++) {
            pending.add(session.request(JSON.createObjectNode().put("type", "get_state")
                    .put("hold", true).put("batchSize", capacity)));
        }
        JsonNode ready = session.nextEvent(TIMEOUT);
        check("batch_held".equals(ready.path("type").asText()) && ready.path("count").asInt() == capacity,
                "RPC peer did not receive entire batch");
        check(pending.stream().noneMatch(Future::isDone), "RPC peer released a held request");
        JsonNode rejected = request(abort, "POST", key, 503);
        check("request not queued".equals(rejected.path("error").asText()), "wrong rejection reason");
        check(!Files.exists(work.resolve("received")), "unadmitted abort was delivered");
        Files.createFile(work.resolve("release"));
        for (var reply : pending) check(reply.get(3, TimeUnit.SECONDS).path("success").asBoolean(), "unreleased query");
        JsonNode accepted = request(abort, "POST", key, 200);
        check(accepted.path("accepted").asBoolean(), "session did not accept retry after admission failure");
    }

    private static void run(Path work, boolean loseAck) throws Exception {
        if (loseAck) Files.createFile(work.resolve("drop-ack"));
        String worker = Path.of("tests/session_checks.py").toAbsolutePath().toString();
        var child = new ProcessBuilder("python3", worker, "--worker", "admission").directory(work.toFile());
        String credential = UUID.randomUUID().toString();
        try (var session = new PiRpcSession(child);
             var service = ControlHttp.listen(0, new DeviceEndpoint(session, "desk", credential)::handle)) {
            URI base = URI.create("http://127.0.0.1:" + service.port() + "/v1/devices/desk/");
            URI state = base.resolve("state");
            JsonNode initial = request(state, "GET", credential, 200);
            String epoch = initial.path("session").asText();
            check(!epoch.isBlank(), "missing device session");
            URI abort = base.resolve("sessions/" + epoch + "/abort");
            if (loseAck) {
                JsonNode failed = request(abort, "POST", credential, 503);
                check("abort outcome unknown".equals(failed.path("error").asText()), "wrong outcome for lost reply");
            } else {
                fullQueue(session, abort, credential, work);
            }
            request(abort, "POST", credential, 409);
            // A later successful query drains earlier writes and proves the original transport is still usable.
            check(epoch.equals(request(state, "GET", credential, 200).path("session").asText()), "session changed");
            check(Files.readAllLines(work.resolve("received")).equals(List.of("abort")), "wrong number of deliveries");
        }
    }

    public static void main(String[] args) throws Exception {
        Path root = Path.of(args[0]);
        run(Files.createDirectory(root.resolve("full")), false);
        System.out.println("PASS device abort at full capacity (" + PiRpcSession.MAX_PENDING
                + " pending): HTTP 503, retry 200, duplicate 409, one delivery");
        run(Files.createDirectory(root.resolve("lost")), true);
        System.out.println("PASS device abort after delivery without reply: HTTP 503, duplicate 409, one delivery");
    }
}
