package bridge.rpc;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import com.sun.net.httpserver.HttpExchange;
import com.sun.net.httpserver.HttpHandler;
import com.sun.net.httpserver.HttpServer;

import java.io.IOException;
import java.net.InetAddress;
import java.net.InetSocketAddress;
import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.util.List;
import java.util.concurrent.ArrayBlockingQueue;
import java.util.concurrent.ThreadPoolExecutor;
import java.util.concurrent.TimeUnit;

final class ControlHttp {
    static final ObjectMapper JSON = new ObjectMapper();
    static final String DEVICE_PATH = "/v1/devices";
    static final String ID = "[A-Za-z0-9_-]{1,64}";

    static String secret(String variable) {
        String value = System.getenv(variable);
        if (value == null || !value.matches("[A-Za-z0-9_-]{32,256}")) {
            throw new IllegalArgumentException("Missing or invalid control credential in configured environment");
        }
        return value;
    }

    static String bearer(HttpExchange request) {
        List<String> values = request.getRequestHeaders().get("Authorization");
        if (values == null || values.size() != 1 || !values.get(0).startsWith("Bearer ")) {
            return "";
        }
        return values.get(0).substring(7);
    }

    static boolean matches(String left, String right) {
        return MessageDigest.isEqual(left.getBytes(StandardCharsets.UTF_8), right.getBytes(StandardCharsets.UTF_8));
    }

    record Service(HttpServer server, ThreadPoolExecutor workers) implements AutoCloseable {
        public void close() {
            server.stop(0);
            workers.shutdownNow();
        }

        int port() {
            return server.getAddress().getPort();
        }
    }

    static Service listen(int port, HttpHandler handler) throws IOException {
        var server = HttpServer.create(new InetSocketAddress(InetAddress.getByName("127.0.0.1"), port), 64);
        var workers = new ThreadPoolExecutor(16, 16, 30, TimeUnit.SECONDS,
                new ArrayBlockingQueue<>(64), new ThreadPoolExecutor.CallerRunsPolicy());
        workers.allowCoreThreadTimeOut(true);
        server.setExecutor(workers);
        server.createContext("/", exchange -> {
            try (exchange) {
                var headers = exchange.getRequestHeaders();
                String length = headers.getFirst("Content-Length");
                boolean hasBody = headers.containsKey("Transfer-Encoding") || (length != null && !length.equals("0"));
                if (exchange.getRequestURI().getRawQuery() != null || hasBody) {
                    error(exchange, 400, "unexpected query or body");
                    return;
                }
                handler.handle(exchange);
            }
        });
        server.start();
        return new Service(server, workers);
    }

    static void error(HttpExchange exchange, int status, String reason) throws IOException {
        reply(exchange, status, JSON.createObjectNode().put("error", reason));
    }

    static void reply(HttpExchange exchange, int status, JsonNode response) throws IOException {
        byte[] body = JSON.writeValueAsBytes(response);
        exchange.getResponseHeaders().set("Content-Type", "application/json; charset=utf-8");
        exchange.getResponseHeaders().set("Cache-Control", "no-store");
        exchange.sendResponseHeaders(status, body.length);
        exchange.getResponseBody().write(body);
    }
}
