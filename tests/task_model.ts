import { appendFileSync, existsSync } from "node:fs";
import { join } from "node:path";
import { setTimeout as sleep } from "node:timers/promises";
import {
    createAssistantMessageEventStream, createFauxCore, createProvider,
    fauxAssistantMessage, fauxText, fauxThinking,
} from "@earendil-works/pi-ai";
import type { SimpleStreamOptions, StreamFunction } from "@earendil-works/pi-ai";
import type { ExtensionAPI } from "@earendil-works/pi-coding-agent";

export default function (pi: ExtensionAPI) {
    const dir = process.env.TASK_MODEL_DIR!;
    const core = createFauxCore({
        provider: "local-task", models: [{ id: "arithmetic", input: ["text"] }],
        tokenSize: { min: 4, max: 4 },
    });
    const stream: StreamFunction<string, SimpleStreamOptions> = (model, context, options) => {
        if (context.messages.some(message => message.role === "system" && message.toolsAdded?.length)) {
            throw new Error("Text task unexpectedly registered tools");
        }
        const users = context.messages.filter(message => message.role === "user");
        if (users.length !== 1) throw new Error("Expected one isolated user message");
        const content = users[0].content;
        const text = typeof content === "string" ? content : content.map(block => block.type === "text" ? block.text : "").join("");
        const match = /^工单 ([a-f0-9]{8})：计算 (\d+) 加 (\d+)。$/.exec(text);
        if (!match) throw new Error("Unexpected task input");
        const [, tag, left, right] = match;
        appendFileSync(join(dir, "calls.jsonl"), JSON.stringify({ tag, pid: process.pid, input: text }) + "\n");
        const answer = tag + " progress; sum = " + (Number(left) + Number(right)) + ".";
        core.setResponses([fauxAssistantMessage([fauxThinking("FIXTURE_PRIVATE_THINKING"), fauxText(answer)])]);

        const source = core.streamSimple(model, context, options);
        const output = createAssistantMessageEventStream();
        (async () => {
            let first = true;
            try {
                for await (const event of source) {
                    output.push(event);
                    if (first && event.type === "text_delta") {
                        first = false;
                        // The observer releases this task only after seeing both devices stream.
                        const deadline = Date.now() + Number(process.env.TASK_MODEL_HOLD_MS ?? 30000);
                        while (!existsSync(join(dir, tag + ".release"))) {
                            if (Date.now() >= deadline) throw new Error("Fixture release timed out");
                            await sleep(15, undefined, { signal: options?.signal });
                        }
                    }
                }
                output.end(await source.result());
            } catch {
                const reason = options?.signal?.aborted ? "aborted" : "error";
                const error = fauxAssistantMessage([], { stopReason: reason });
                output.push({ type: "error", reason, error });
                output.end(error);
            }
        })();
        return output;
    };
    pi.registerProvider(createProvider({
        id: core.provider, models: core.models,
        auth: { apiKey: { name: "Local model", resolve: async () => ({ auth: {} }) } },
        api: { stream, streamSimple: stream },
    }));
}
