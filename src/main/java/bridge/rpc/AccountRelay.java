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
    private record Device(URI address, String credential, Semaphore slots) {}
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
            var devices = accounts.get(row.path("owner").asText());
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
            devices.put(device, new Device(address, key, new Semaphore(2)));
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
            var list = JSON.createArrayNode();
            devices.keySet().forEach(list::add);
            reply(exchange, 200, list);
            return;
        }
        var route = ROUTE.matcher(path);
        if (!route.matches() || !devices.containsKey(route.group(1))) {
            error(exchange, 404, "unknown device or operation");
            return;
        }
        boolean state = route.group(2).equals("state");
        if (!(state ? "GET" : "POST").equals(method)) {
            error(exchange, 405, "method not allowed");
            return;
        }
        Device device = devices.get(route.group(1));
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
                forward(exchange, device, route.group(1), route.group(2), state);
            } finally {
                device.slots.release();
            }
        } finally {
            account.slots.release();
        }
    }

    private void forward(HttpExchange exchange, Device device, String id, String operation, boolean state) throws IOException {
        String path = exchange.getRequestURI().getRawPath();
        String method = exchange.getRequestMethod();
        var request = HttpRequest.newBuilder(device.address.resolve(path))
                .timeout(Duration.ofSeconds(6)).header("Authorization", "Bearer " + device.credential)
                .method(method, HttpRequest.BodyPublishers.noBody()).build();
        var pending = transport.sendAsync(request, ignored -> smallReply());
        HttpResponse<byte[]> response;
        try {
            response = pending.get(7, TimeUnit.SECONDS);
        } catch (InterruptedException interrupted) {
            Thread.currentThread().interrupt();
            error(exchange, 503, state ? "relay interrupted" : "abort outcome unconfirmed");
            return;
        } catch (Exception failed) {
            error(exchange, 502, state ? "device unavailable" : "abort outcome unconfirmed");
            return;
        } finally {
            pending.cancel(true);
        }
        if (response.statusCode() == 409) {
            error(exchange, 409, "stale session or abort already requested");
            return;
        }
        if (response.statusCode() != 200) {
            error(exchange, 502, state ? "device unavailable" : "abort outcome unconfirmed");
            return;
        }
        JsonNode data;
        try {
            data = JSON.readTree(response.body());
        } catch (IOException malformed) {
            error(exchange, 502, "unexpected device response");
            return;
        }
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
        } else {
            safe.put("accepted", true);
        }
        reply(exchange, 200, safe);
    }

    private static HttpResponse.BodySubscriber<byte[]> smallReply() {
        var buffer = new ByteArrayOutputStream();
        var consumer = HttpResponse.BodySubscribers.ofByteArrayConsumer(part -> part.ifPresent(bytes -> {
            if (bytes.length > 4096 - buffer.size()) throw new IllegalArgumentException("Device response too large");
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
