package bridge.rpc;

import com.fasterxml.jackson.databind.JsonNode;
import com.sun.net.httpserver.HttpExchange;

import java.io.ByteArrayOutputStream;
import java.io.IOException;
import java.net.URI;
import java.net.http.HttpClient;
import java.net.http.HttpRequest;
import java.net.http.HttpResponse;
import java.nio.charset.StandardCharsets;
import java.nio.file.Path;
import java.security.MessageDigest;
import java.security.NoSuchAlgorithmException;
import java.time.Duration;
import java.util.HashMap;
import java.util.HashSet;
import java.util.HexFormat;
import java.util.Map;
import java.util.Set;
import java.util.TreeMap;
import java.util.concurrent.Semaphore;
import java.util.concurrent.TimeUnit;
import java.util.regex.Pattern;

import static bridge.rpc.ControlHttp.*;

public final class AccountRelay {
    private record Device(String owner, URI address, String credential, Semaphore slots) {}
    private record Account(Map<String, Device> devices, Semaphore slots) {}
    private final Map<String, Account> byPrincipal = new HashMap<>();
    private static final Pattern ROUTE = Pattern.compile("/v1/devices/(" + ID
            + ")/(state|sessions/[0-9a-f-]{36}/abort)");
    private final HttpClient transport = HttpClient.newBuilder().connectTimeout(Duration.ofSeconds(2))
            .followRedirects(HttpClient.Redirect.NEVER).build();

    private AccountRelay(JsonNode config) {
        Map<String, Map<String, Device>> accounts = new HashMap<>();
        Set<String> credentials = new HashSet<>();
        if (!config.path("accounts").isArray() || !config.path("devices").isArray()) {
            throw new IllegalArgumentException("Expected accounts and devices arrays");
        }
        for (var row : config.get("accounts")) {
            String owner = id(row);
            String key = fingerprint(secret(row.path("credentialEnv").asText()));
            var devices = new TreeMap<String, Device>();
            if (!credentials.add(key) || accounts.putIfAbsent(owner, devices) != null) {
                throw new IllegalArgumentException("Duplicate account or credential");
            }
            byPrincipal.put(key, new Account(devices, new Semaphore(4)));
        }
        Set<String> deviceIds = new HashSet<>();
        for (var row : config.get("devices")) {
            String device = id(row);
            String owner = row.path("owner").asText();
            var devices = accounts.get(owner);
            String key = secret(row.path("credentialEnv").asText());
            if (devices == null || !deviceIds.add(device) || !credentials.add(fingerprint(key))) {
                throw new IllegalArgumentException("Invalid device owner, duplicate device or reused credential");
            }
            URI address = URI.create(row.path("baseUrl").asText());
            boolean local = "http".equals(address.getScheme()) && "127.0.0.1".equals(address.getHost());
            if ((!local && !"https".equals(address.getScheme())) || address.getHost() == null
                    || address.getUserInfo() != null || address.getRawQuery() != null
                    || address.getRawFragment() != null || !Set.of("", "/").contains(address.getPath())) {
                throw new IllegalArgumentException("Expected an HTTPS device origin or IPv4 loopback HTTP origin");
            }
            devices.put(device, new Device(owner, address, key, new Semaphore(2)));
        }
    }

    private static String id(JsonNode record) {
        String value = record.path("id").asText("");
        if (!value.matches(ID)) {
            throw new IllegalArgumentException("Invalid identifier");
        }
        return value;
    }

    private static String fingerprint(String value) {
        try {
            return HexFormat.of().formatHex(MessageDigest.getInstance("SHA-256").digest(value.getBytes(StandardCharsets.UTF_8)));
        } catch (NoSuchAlgorithmException impossible) {
            throw new AssertionError(impossible);
        }
    }

    private void handle(HttpExchange exchange) throws IOException {
        var account = byPrincipal.get(fingerprint(bearer(exchange)));
        if (account == null) {
            error(exchange, 401, "account authentication required");
            return;
        }
        var devices = account.devices;
        String path = exchange.getRequestURI().getRawPath();
        String method = exchange.getRequestMethod();
        if (method.equals("GET") && path.equals(DEVICE_PATH)) {
            TaskHttp.noBodyOrQuery(exchange);
            var list = JSON.createArrayNode();
            devices.keySet().forEach(list::add);
            reply(exchange, 200, list);
            return;
        }
        var task = TaskHttp.route(path);
        var legacy = ROUTE.matcher(path);
        if (task == null && !legacy.matches()) {
            error(exchange, 404, "unknown device or operation");
            return;
        }
        String id = task == null ? legacy.group(1) : task.device();
        Device device = devices.get(id);
        if (device == null) {
            error(exchange, 404, "unknown device or operation");
            return;
        }
        // Forwarding permits cover upstream work; an upload still arriving has no upstream request.
        var input = task == null ? null : TaskHttp.read(exchange, task);
        if (!account.slots.tryAcquire()) {
            error(exchange, 429, "account request limit reached");
            return;
        }
        try {
            if (!device.slots.tryAcquire()) {
                error(exchange, 429, "device request limit reached");
                return;
            }
            try {
                if (task != null) {
                    forwardTask(exchange, device, task, input);
                } else {
                    forwardLegacy(exchange, device, id, legacy.group(2));
                }
            } finally {
                device.slots.release();
            }
        } finally {
            account.slots.release();
        }
    }

    private HttpRequest.Builder request(Device device, String path) {
        return HttpRequest.newBuilder(device.address.resolve(path))
                .timeout(Duration.ofSeconds(6)).header("Authorization", "Bearer " + device.credential);
    }

    private HttpResponse<byte[]> send(HttpRequest request, int maxBytes, String failureMessage) {
        var pending = transport.sendAsync(request, ignored -> smallReply(maxBytes));
        try {
            return pending.get(7, TimeUnit.SECONDS);
        } catch (InterruptedException interrupted) {
            Thread.currentThread().interrupt();
            throw new TaskHttp.Problem(503, failureMessage);
        } catch (Exception failed) {
            throw new TaskHttp.Problem(502, failureMessage);
        } finally {
            pending.cancel(true);
        }
    }

    private void forwardTask(HttpExchange exchange, Device device, TaskHttp.Route task, TaskHttp.Input input) throws IOException {
        var action = task.action();
        String path = exchange.getRequestURI().getRawPath();
        if (action == TaskHttp.Action.EVENTS) path += "?after=" + input.after();
        var builder = request(device, path).header(TaskHttp.PRINCIPAL_HEADER, device.owner);
        var body = HttpRequest.BodyPublishers.noBody();
        if (action == TaskHttp.Action.SUBMIT) {
            builder.header("Content-Type", "application/json");
            body = HttpRequest.BodyPublishers.ofByteArray(JSON.writeValueAsBytes(JSON.createObjectNode().put("prompt", input.prompt())));
        }
        var response = send(builder.method(action.method, body).build(), 128 * 1024, "device response unavailable");
        int status = response.statusCode();
        int expected = action == TaskHttp.Action.SUBMIT ? 202 : 200;
        if (status != expected) {
            throw switch (status) {
                case 400 -> new TaskHttp.Problem(400, "invalid task request or cursor");
                case 404 -> new TaskHttp.Problem(404, "unknown task");
                case 409 -> new TaskHttp.Problem(409, "session or task conflict");
                case 410 -> new TaskHttp.Problem(410, "task record expired");
                case 413 -> new TaskHttp.Problem(413, "task request too large");
                case 429 -> new TaskHttp.Problem(429, "device task limit reached");
                case 503 -> new TaskHttp.Problem(503, "device task service unavailable");
                default -> new TaskHttp.Problem(502, "unexpected device response");
            };
        }
        reply(exchange, status, TaskHttp.response(task, device.owner, input, decode(response)));
    }

    private void forwardLegacy(HttpExchange exchange, Device device, String id, String operation) throws IOException {
        TaskHttp.noBodyOrQuery(exchange);
        boolean state = operation.equals("state");
        String method = exchange.getRequestMethod();
        if (!(state ? "GET" : "POST").equals(method)) {
            error(exchange, 405, "method not allowed");
            return;
        }
        var req = request(device, exchange.getRequestURI().getRawPath())
                .method(method, HttpRequest.BodyPublishers.noBody()).build();
        var response = send(req, 4096, state ? "device unavailable" : "abort outcome unconfirmed");
        if (response.statusCode() == 409) {
            error(exchange, 409, "stale session or abort already requested");
            return;
        }
        if (response.statusCode() != 200) {
            error(exchange, 502, state ? "device unavailable" : "abort outcome unconfirmed");
            return;
        }
        JsonNode data = decode(response);
        String session = data == null ? "" : data.path("session").asText("");
        if (data == null || !id.equals(data.path("device").asText()) || !session.matches("[0-9a-f-]{36}")
                || (state ? !data.path("isStreaming").isBoolean()
                : !operation.equals("sessions/" + session + "/abort") || !data.path("accepted").booleanValue())) {
            error(exchange, 502, "unexpected device response");
            return;
        }
        var safe = JSON.createObjectNode().put("device", id).put("session", session);
        if (state) {
            safe.put("isStreaming", data.get("isStreaming").booleanValue());
            if (data.has("stateProbeUnavailable")) {
                if (!data.get("stateProbeUnavailable").isBoolean()) {
                    error(exchange, 502, "unexpected device state");
                    return;
                }
                safe.set("stateProbeUnavailable", data.get("stateProbeUnavailable"));
            }
        } else {
            safe.put("accepted", true);
        }
        reply(exchange, 200, safe);
    }

    private static JsonNode decode(HttpResponse<byte[]> response) {
        try {
            return TaskHttp.decodeJson(response.body());
        } catch (IOException malformed) {
            throw new TaskHttp.Problem(502, "unexpected device response");
        }
    }

    private static HttpResponse.BodySubscriber<byte[]> smallReply(int limit) {
        var buffer = new ByteArrayOutputStream();
        var consumer = HttpResponse.BodySubscribers.ofByteArrayConsumer(part -> part.ifPresent(bytes -> {
            if (bytes.length > limit - buffer.size()) throw new IllegalArgumentException("Device response too large");
            buffer.writeBytes(bytes);
        }));
        return HttpResponse.BodySubscribers.mapping(consumer, unused -> buffer.toByteArray());
    }

    public static void main(String[] args) throws Exception {
        if (args.length != 2) throw new IllegalArgumentException("Usage: AccountRelay CONFIG_JSON PORT");
        var relay = new AccountRelay(JSON.readTree(Path.of(args[0]).toFile()));
        var service = listen(Integer.parseInt(args[1]), relay::handle);
        Runtime.getRuntime().addShutdownHook(new Thread(service::close));
        System.out.println("listening=" + service.port());
    }
}
