package bridge.rpc;

import com.fasterxml.jackson.databind.JsonNode;

/**
 * One observed tool invocation on one Pi session. Its result describes the
 * observed RPC execution. The tool's own receipt is the authority on side effects.
 * Keep each instance with the device session that delivered its start event.
 */
public final class ToolExecution {
    public enum Result { RUNNING, REPORTED_SUCCESS, REPORTED_ERROR, UNKNOWN }

    private final String toolCallId;
    private final String toolName;
    private Result result = Result.RUNNING;

    public ToolExecution(JsonNode startEvent) {
        if (!"tool_execution_start".equals(startEvent.path("type").asText())
                || !startEvent.path("toolCallId").isTextual() || startEvent.path("toolCallId").asText().isBlank()
                || !startEvent.path("toolName").isTextual() || startEvent.path("toolName").asText().isBlank()) {
            throw new IllegalArgumentException("expected a tool_execution_start event with call ID and tool name");
        }
        toolCallId = startEvent.get("toolCallId").textValue();
        toolName = startEvent.get("toolName").textValue();
    }

    public String toolCallId() {
        return toolCallId;
    }

    public synchronized Result result() {
        return result;
    }

    public synchronized void onEvent(JsonNode event) {
        if (result != Result.RUNNING || !"tool_execution_end".equals(event.path("type").asText())
                || !toolCallId.equals(event.path("toolCallId").textValue())
                || !toolName.equals(event.path("toolName").textValue())) {
            return;
        }
        if (!event.path("isError").isBoolean()) {
            result = Result.UNKNOWN;
            throw new IllegalArgumentException("tool_execution_end omitted boolean isError");
        }
        result = event.get("isError").booleanValue() ? Result.REPORTED_ERROR : Result.REPORTED_SUCCESS;
    }

    public synchronized void onDisconnect() {
        if (result == Result.RUNNING) {
            result = Result.UNKNOWN;
        }
    }
}
