package bridge.rpc;

import com.fasterxml.jackson.databind.DeserializationFeature;
import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectReader;
import com.fasterxml.jackson.databind.node.ObjectNode;
import com.sun.net.httpserver.HttpExchange;

import java.io.IOException;
import java.nio.ByteBuffer;
import java.nio.charset.StandardCharsets;
import java.util.Set;
import java.util.regex.Pattern;

import static bridge.rpc.ControlHttp.*;

final class TaskHttp {
    private static final String UUID = "[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}";
    private static final Pattern PATH = Pattern.compile(DEVICE_PATH + "/(" + ID + ")/sessions/(" + UUID
            + ")/tasks/(" + UUID + ")(?:/(events|result|cancel))?");
    private static final Pattern JSON_MEDIA = Pattern.compile(
            "application/json(?:\\s*;\\s*charset\\s*=\\s*(?:utf-8|\"utf-8\"))?", Pattern.CASE_INSENSITIVE);
    private static final int MAX_REQUEST = 16 * 1024;
    static final String PRINCIPAL_HEADER = "X-Pi-Principal";
    private static final ObjectReader READER = JSON.reader()
            .with(DeserializationFeature.FAIL_ON_TRAILING_TOKENS, DeserializationFeature.FAIL_ON_READING_DUP_TREE_KEY);
    private static final Set<String> STATES = Set.of("queued", "running", "succeeded", "failed", "cancelled", "unknown");
    private static final Set<String> EVENT_KINDS = Set.of("queued", "running", "text", "succeeded", "failed",
            "cancelled", "unknown", "cancelling");
    private static final Set<String> ERRORS = Set.of("launch_failed", "prompt_rejected", "pi_unavailable",
            "task_timeout", "output_limit", "model_error", "invalid_completion", "unsupported_response");

    enum Action {
        SUBMIT("PUT"), EVENTS("GET"), RESULT("GET"), CANCEL("POST");
        final String method;
        Action(String method) { this.method = method; }
    }

    record Route(String device, String epoch, String task, Action action) {}
    record Input(String prompt, long after) {}

    static final class Problem extends RuntimeException {
        private final int status;
        Problem(int status, String message) {
            super(message);
            this.status = status;
        }
        int status() { return status; }
    }

    static Route route(String path) {
        var matcher = PATH.matcher(path);
        if (!matcher.matches()) return null;
        String suffix = matcher.group(4);
        var action = suffix == null ? Action.SUBMIT : switch (suffix) {
            case "events" -> Action.EVENTS;
            case "result" -> Action.RESULT;
            case "cancel" -> Action.CANCEL;
            default -> throw new AssertionError();
        };
        return new Route(matcher.group(1), matcher.group(2), matcher.group(3), action);
    }

    static String principal(HttpExchange exchange) {
        var principals = exchange.getRequestHeaders().get(PRINCIPAL_HEADER);
        if (principals == null || principals.size() != 1 || !principals.get(0).matches(ID)) {
            throw new Problem(401, "device task principal required");
        }
        return principals.get(0);
    }

    static Input read(HttpExchange exchange, Route route) throws IOException {
        if (!route.action.method.equals(exchange.getRequestMethod())) throw new Problem(405, "method not allowed");
        String query = exchange.getRequestURI().getRawQuery();
        if (route.action == Action.EVENTS) {
            requireEmptyBody(exchange);
            long after = 0;
            if (query != null) {
                if (!query.matches("after=(?:0|[1-9][0-9]{0,18})")) throw new Problem(400, "invalid event cursor");
                try {
                    after = Long.parseLong(query.substring("after=".length()));
                } catch (NumberFormatException invalid) {
                    throw new Problem(400, "invalid event cursor");
                }
            }
            return new Input(null, after);
        }
        if (query != null) throw new Problem(400, "unexpected query");
        if (route.action == Action.SUBMIT) return new Input(readPrompt(exchange), 0);
        requireEmptyBody(exchange);
        return new Input(null, 0);
    }

    static void noBodyOrQuery(HttpExchange exchange) {
        if (exchange.getRequestURI().getRawQuery() != null) throw new Problem(400, "unexpected query");
        requireEmptyBody(exchange);
    }

    private static void requireEmptyBody(HttpExchange exchange) {
        var headers = exchange.getRequestHeaders();
        String length = headers.getFirst("Content-Length");
        if (headers.containsKey("Transfer-Encoding") || (length != null && !length.equals("0"))) {
            throw new Problem(400, "unexpected request body");
        }
    }

    private static String readPrompt(HttpExchange exchange) throws IOException {
        var headers = exchange.getRequestHeaders();
        var types = headers.get("Content-Type");
        if (types == null || types.size() != 1 || !JSON_MEDIA.matcher(types.get(0)).matches()
                || headers.containsKey("Content-Encoding")) {
            throw new Problem(415, "expected UTF-8 application/json");
        }
        String length = headers.getFirst("Content-Length");
        if (length != null) {
            try {
                long bytes = Long.parseLong(length);
                if (bytes < 0) throw new Problem(400, "invalid content length");
                if (bytes > MAX_REQUEST) throw new Problem(413, "task request too large");
            } catch (NumberFormatException invalid) {
                throw new Problem(400, "invalid content length");
            }
        }
        byte[] bytes = exchange.getRequestBody().readNBytes(MAX_REQUEST + 1);
        if (bytes.length > MAX_REQUEST) throw new Problem(413, "task request too large");
        JsonNode data;
        try {
            data = decodeJson(bytes);
        } catch (IOException malformed) {
            throw new Problem(400, "invalid task JSON");
        }
        if (data == null || !data.isObject() || data.size() != 1 || !data.path("prompt").isTextual()) {
            throw new Problem(400, "expected one prompt field");
        }
        String prompt = data.get("prompt").textValue();
        if (!validPrompt(prompt)) throw new Problem(400, "invalid task text");
        return prompt;
    }

    static JsonNode decodeJson(byte[] bytes) throws IOException {
        String json = StandardCharsets.UTF_8.newDecoder().decode(ByteBuffer.wrap(bytes)).toString();
        return READER.readTree(json);
    }

    static boolean validPrompt(String prompt) {
        if (prompt == null || prompt.length() > 2048 || prompt.indexOf('\0') >= 0) return false;
        int first = prompt.codePoints().filter(c -> c != 0xfeff && !Character.isWhitespace(c) && !Character.isSpaceChar(c))
                .findFirst().orElse(-1);
        return first >= 0 && first != '/' && first != '!' && prompt.codePoints().noneMatch(c -> c >= 0xd800 && c <= 0xdfff);
    }

    /** Validate remote identities and copy only the public fields for this route. */
    static ObjectNode response(Route route, String owner, Input input, JsonNode data) {
        if (data == null || !owner.equals(data.path("owner").textValue())
                || !route.device.equals(data.path("device").textValue())
                || !route.epoch.equals(data.path("session").textValue())
                || !route.task.equals(data.path("task").textValue())) throw badResponse();
        String state = data.path("state").asText("");
        if (!STATES.contains(state)) throw badResponse();
        var safe = JSON.createObjectNode().put("device", route.device).put("session", route.epoch)
                .put("task", route.task).put("state", state);
        if (route.action == Action.RESULT) {
            if (state.equals("succeeded")) {
                safe.put("text", textField(data, "text", 8192));
            } else if (data.has("error")) {
                String code = data.path("error").asText("");
                if (!ERRORS.contains(code)) throw badResponse();
                safe.put("error", code);
            }
        } else if (route.action == Action.EVENTS) {
            copyEvents(data, safe, input.after);
        }
        return safe;
    }

    private static void copyEvents(JsonNode data, ObjectNode safe, long after) {
        var events = data.path("events");
        if (!events.isArray() || events.size() > 16
                || !data.path("more").isBoolean() || !data.path("lost").isBoolean()) throw badResponse();
        long first = unsignedLong(data, "first");
        long next = unsignedLong(data, "next");
        boolean lost = data.get("lost").booleanValue();
        boolean more = data.get("more").booleanValue();
        if (first == 0 || lost != (after < first - 1) || (events.isEmpty() && (lost || more))) throw badResponse();
        var list = safe.putArray("events");
        long last = lost ? first - 1 : after;
        for (var event : events) {
            long seq = unsignedLong(event, "seq");
            String kind = event.path("kind").asText("");
            if (seq != last + 1 || !EVENT_KINDS.contains(kind)) throw badResponse();
            var item = list.addObject().put("seq", seq).put("kind", kind);
            if (kind.equals("text")) item.put("text", textField(event, "text", 256));
            last = seq;
        }
        if (next != last) throw badResponse();
        safe.put("next", next).put("first", first).put("lost", lost).put("more", more);
    }

    private static long unsignedLong(JsonNode object, String key) {
        var value = object.path(key);
        if (!value.isIntegralNumber() || !value.canConvertToLong() || value.longValue() < 0) throw badResponse();
        return value.longValue();
    }

    private static String textField(JsonNode object, String key, int limit) {
        var value = object.path(key);
        if (!value.isTextual() || value.textValue().length() > limit) throw badResponse();
        return value.textValue();
    }

    private static Problem badResponse() { return new Problem(502, "unexpected device response"); }
}
