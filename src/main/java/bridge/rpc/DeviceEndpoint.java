package bridge.rpc;

import com.fasterxml.jackson.databind.JsonNode;
import com.sun.net.httpserver.HttpExchange;

import java.io.IOException;
import java.time.Duration;
import java.util.UUID;
import java.util.concurrent.Future;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.TimeoutException;
import java.util.concurrent.atomic.AtomicBoolean;
import java.util.function.Supplier;

import static bridge.rpc.ControlHttp.*;

public final class DeviceEndpoint {
    private final PiRpcSession session;
    private final String device;
    private final String credential;
    private final String epoch = UUID.randomUUID().toString();
    private final AtomicBoolean abortDispatched = new AtomicBoolean();
    private final DeviceTasks tasks;

    public DeviceEndpoint(PiRpcSession session, String device, String credential) {
        this(session, device, credential, null);
    }

    private DeviceEndpoint(PiRpcSession session, String device, String credential,
                           Supplier<ProcessBuilder> taskProcess) {
        if (!device.matches(ID) || credential == null || !credential.matches("[A-Za-z0-9_-]{32,256}")) {
            throw new IllegalArgumentException("Invalid device binding");
        }
        this.session = session;
        this.device = device;
        this.credential = credential;
        this.tasks = taskProcess == null ? null : new DeviceTasks(device, epoch, taskProcess);
    }

    public void handle(HttpExchange exchange) throws IOException {
        if (!matches(bearer(exchange), credential)) {
            error(exchange, 401, "device authentication required");
            return;
        }
        String path = exchange.getRequestURI().getRawPath();
        var taskRoute = TaskHttp.route(path);
        if (taskRoute != null) {
            handleTask(exchange, taskRoute);
            return;
        }
        TaskHttp.noBodyOrQuery(exchange);
        String base = DEVICE_PATH + "/" + device;
        String method = exchange.getRequestMethod();
        boolean state = method.equals("GET") && path.equals(base + "/state");
        boolean abort = method.equals("POST") && path.equals(base + "/sessions/" + epoch + "/abort");
        if (!state && !abort) {
            if (method.equals("POST") && path.matches(base + "/sessions/[0-9a-f-]{36}/abort")) {
                error(exchange, 409, "stale session");
            } else {
                error(exchange, 404, "unknown route");
            }
            return;
        }
        if (tasks != null && tasks.busy()) {
            if (state) {
                reply(exchange, 200, JSON.createObjectNode().put("device", device).put("session", epoch)
                        .put("isStreaming", true));
            } else {
                error(exchange, 409, "use the active task's cancel route");
            }
            return;
        }
        if (abort && !abortDispatched.compareAndSet(false, true)) {
            error(exchange, 409, "abort already requested for this session");
            return;
        }

        Future<JsonNode> pending;
        try {
            var command = JSON.createObjectNode().put("type", state ? "get_state" : "abort");
            pending = session.request(command);
        } catch (IOException notQueued) {
            if (abort) abortDispatched.set(false);
            unavailable(exchange, state, "request not queued");
            return;
        }
        JsonNode response;
        try {
            response = pending.get(4, TimeUnit.SECONDS);
        } catch (InterruptedException interrupted) {
            Thread.currentThread().interrupt();
            error(exchange, 503, abort ? "abort outcome unknown" : "device interrupted");
            return;
        } catch (Exception failed) {
            unavailable(exchange, state, abort ? "abort outcome unknown" : "Pi unavailable");
            return;
        }
        if (!response.path("success").isBoolean() || !response.path("success").booleanValue()) {
            error(exchange, 502, "Pi rejected the request");
            return;
        }
        var result = JSON.createObjectNode().put("device", device).put("session", epoch);
        if (state) {
            JsonNode streaming = response.path("data").path("isStreaming");
            if (!streaming.isBoolean()) {
                error(exchange, 502, "invalid Pi state");
                return;
            }
            result.put("isStreaming", streaming.booleanValue());
        } else {
            result.put("accepted", true);
        }
        reply(exchange, 200, result);
    }

    private void unavailable(HttpExchange exchange, boolean state, String reason) throws IOException {
        if (state && tasks != null) {
            // Standalone tasks launch independent processes in the same device epoch.
            reply(exchange, 200, JSON.createObjectNode().put("device", device).put("session", epoch)
                    .put("isStreaming", tasks.busy()).put("stateProbeUnavailable", true));
        } else {
            error(exchange, 503, reason);
        }
    }

    private void handleTask(HttpExchange exchange, TaskHttp.Route route) throws IOException {
        if (tasks == null || !device.equals(route.device())) {
            error(exchange, 404, "unknown task endpoint");
            return;
        }
        if (!epoch.equals(route.epoch())) {
            error(exchange, 409, "stale session");
            return;
        }
        try {
            String owner = TaskHttp.principal(exchange);
            var input = TaskHttp.read(exchange, route);
            JsonNode output = switch (route.action()) {
                case SUBMIT -> tasks.submit(owner, route.task(), input.prompt());
                case EVENTS -> tasks.events(owner, route.task(), input.after());
                case RESULT -> tasks.result(owner, route.task());
                case CANCEL -> tasks.cancel(owner, route.task());
            };
            reply(exchange, route.action() == TaskHttp.Action.SUBMIT ? 202 : 200, output);
        } catch (DeviceTasks.Problem problem) {
            error(exchange, problem.status(), problem.getMessage());
        }
    }

    private static ProcessBuilder piProcess(String executable) {
        var builder = new ProcessBuilder(executable, "--mode", "rpc", "--no-session", "--offline",
                "--no-tools", "--no-extensions", "--no-mcp", "--no-skills", "--no-prompt-templates",
                "--no-context-files", "--no-approve", "--system-prompt",
                "Respond to the user's text request using the information supplied in the conversation.");
        builder.environment().remove("PI_DEVICE_CREDENTIAL");
        return builder;
    }

    private static void drainStandaloneEvents(PiRpcSession session) {
        var idleWait = Duration.ofDays(1);
        while (!Thread.currentThread().isInterrupted()) {
            try {
                session.nextEvent(idleWait);
            } catch (TimeoutException idle) {
                // An idle device can remain connected for another interval.
            } catch (InterruptedException closing) {
                Thread.currentThread().interrupt();
                return;
            } catch (IOException closed) {
                return;
            }
        }
    }

    public static void main(String[] args) throws Exception {
        if (args.length != 3) {
            throw new IllegalArgumentException("Usage: DeviceEndpoint DEVICE PORT PI_EXECUTABLE");
        }
        String credential = secret("PI_DEVICE_CREDENTIAL");
        var session = new PiRpcSession(piProcess(args[2]));
        try {
            var endpoint = new DeviceEndpoint(session, args[0], credential, () -> piProcess(args[2]));
            var events = new Thread(() -> drainStandaloneEvents(session), "pi-device-events");
            events.setDaemon(true);
            events.start();
            var service = listen(Integer.parseInt(args[1]), endpoint::handle);
            Runtime.getRuntime().addShutdownHook(new Thread(() -> {
                service.close();
                events.interrupt();
                endpoint.tasks.close();
                try {
                    session.close();
                } catch (IOException failed) {
                    System.err.println("Could not confirm Pi shutdown");
                }
            }));
            System.out.println("listening=" + service.port());
        } catch (Exception failure) {
            session.close();
            throw failure;
        }
    }
}
