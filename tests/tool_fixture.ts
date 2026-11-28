import { appendFileSync, existsSync, writeFileSync } from "node:fs";
import { setTimeout as sleep } from "node:timers/promises";
import { Type, fauxAssistantMessage, fauxProvider, fauxToolCall } from "@earendil-works/pi-ai";
import type { ExtensionAPI } from "@earendil-works/pi-coding-agent";

const toolName = "record_receipt";

export default function (pi: ExtensionAPI) {
    const scripted = fauxProvider({
        provider: "fixture",
        models: [{ id: "fixed", input: ["text"] }],
    });
    scripted.setResponses([
        fauxAssistantMessage(fauxToolCall(toolName, {}), { stopReason: "toolUse" }),
        fauxAssistantMessage("Recorded."),
    ]);
    pi.registerProvider(scripted.provider);

    pi.registerTool({
        name: toolName,
        label: "Record receipt",
        description: "Create one receipt in the isolated working directory.",
        parameters: Type.Object({}),
        async execute(callId, _args, signal, onUpdate) {
            async function checkpoint(name: string) {
                onUpdate?.({
                    content: [{ type: "text", text: name }],
                    details: { checkpoint: name },
                });
                while (!existsSync(name + ".release")) {
                    await sleep(20, undefined, { signal });
                }
                signal?.throwIfAborted();
            }

            appendFileSync("invocations", callId + "\n");
            try {
                await checkpoint("before");
                // Receipt creation is the effect. Exclusive creation rejects a duplicate.
                writeFileSync("receipt", callId + "\n", { flag: "wx" });
                await checkpoint("after");
                return { content: [{ type: "text", text: "Recorded." }], details: {} };
            } catch (error) {
                if (signal?.aborted) writeFileSync("cancel-observed", callId + "\n");
                throw error;
            }
        },
    });
}
