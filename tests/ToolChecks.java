package bridge.rpc;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;

import java.io.IOException;
import java.time.Duration;
import java.util.Arrays;
import java.util.concurrent.ExecutionException;
import java.util.concurrent.Future;
import java.util.concurrent.TimeUnit;

/** Exercises the same receiver with a direct Pi child or a detachable test transport. */
public final class ToolChecks {
    private static final ObjectMapper JSON = new ObjectMapper();
    private static final Duration WAIT = Duration.ofSeconds(12);

    private static void check(boolean condition, String message) {
        if (!condition) throw new AssertionError(message);
    }

    public static void main(String[] args) throws Exception {
        String mode = args[0];
        String checkpoint = args[1];
        boolean disconnect = mode.equals("disconnect") || mode.equals("cancel-disconnect");
        boolean cancel = mode.equals("cancel") || mode.equals("cancel-disconnect");
        boolean remoteCancel = mode.equals("remote-cancel");
        ProcessBuilder child = new ProcessBuilder(Arrays.copyOfRange(args, 2, args.length));
        String deviceKey = child.environment().remove("PI_DEVICE_CREDENTIAL");
        try (var session = new PiRpcSession(child);
             var remote = remoteCancel ? ControlHttp.listen(0, new DeviceEndpoint(session, "desk", deviceKey)::handle) : null) {
            JsonNode reply = session.request(JSON.createObjectNode().put("type", "prompt")
                            .put("message", "Record the fixed receipt."))
                    .get(WAIT.toSeconds(), TimeUnit.SECONDS);
            check(reply.path("success").asBoolean()
                    && "started".equals(reply.at("/data/disposition").asText()), "prompt was not started");

            ToolExecution tool = null;
            Future<JsonNode> abort = null;
            boolean reached = false;
            for (;;) {
                JsonNode event;
                try {
                    event = session.nextEvent(WAIT);
                } catch (IOException lost) {
                    if (!disconnect || !reached || tool == null) throw lost;
                    tool.onDisconnect();
                    ToolExecution.Result expected = checkpoint.equals("terminal")
                            ? ToolExecution.Result.REPORTED_SUCCESS : ToolExecution.Result.UNKNOWN;
                    check(tool.result() == expected, "unexpected result at disconnect");
                    if (cancel) {
                        check(abort != null, "missing abort request");
                        try {
                            abort.get(WAIT.toSeconds(), TimeUnit.SECONDS);
                            throw new AssertionError("abort acknowledgement should have been lost");
                        } catch (ExecutionException e) {
                            check(e.getCause() instanceof IOException, "expected an RPC disconnect");
                        }
                    }
                    System.out.println("client=" + tool.result() + " id=" + tool.toolCallId());
                    return;
                }
                String type = event.path("type").asText();
                if ("tool_execution_start".equals(type)) {
                    check(tool == null && "record_receipt".equals(event.path("toolName").asText()), "unexpected invocation");
                    tool = new ToolExecution(event);
                }
                if (tool != null) tool.onEvent(event);
                if (checkpoint.equals("terminal") && "tool_execution_end".equals(type)) reached = true;
                if ("tool_execution_update".equals(type)
                        && checkpoint.equals(event.at("/partialResult/details/checkpoint").asText())) {
                    check(!reached && tool != null && tool.toolCallId().equals(event.path("toolCallId").asText()),
                            "unexpected checkpoint");
                    reached = true;
                    if (cancel) abort = session.request(JSON.createObjectNode().put("type", "abort"));
                    if (remoteCancel) System.out.println("listening=" + remote.port());
                }
                if ("agent_settled".equals(type)) {
                    check(!disconnect && reached && tool != null, "unexpected settlement");
                    check(event.path("aborted").isBoolean() && event.get("aborted").asBoolean() == (cancel || remoteCancel),
                            "unexpected settled state");
                    if (cancel) {
                        check(abort != null && abort.get(WAIT.toSeconds(), TimeUnit.SECONDS).path("success").asBoolean(),
                                "abort not acknowledged");
                    }
                    ToolExecution.Result expected = cancel || remoteCancel
                            ? ToolExecution.Result.REPORTED_ERROR : ToolExecution.Result.REPORTED_SUCCESS;
                    check(tool.result() == expected, "unexpected tool outcome " + tool.result());
                    // Keep the same device session alive for the HTTP driver's duplicate and idle-state checks.
                    if (remoteCancel) check(System.in.read() == '\n', "HTTP driver ended early");
                    session.finish(WAIT);
                    tool.onDisconnect();
                    check(tool.result() == expected, "lost final result on shutdown");
                    System.out.println("client=" + tool.result() + " id=" + tool.toolCallId());
                    return;
                }
            }
        }
    }
}
