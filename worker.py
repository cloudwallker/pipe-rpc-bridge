"""Fault fixture for the two state commands used by the Java RPC client."""

import json
import sys
import time


def send(record):
    print(json.dumps(record, ensure_ascii=False, separators=(",", ":")), flush=True)


def serve(mode):
    for line in sys.stdin:
        request = json.loads(line)
        command = request["type"]
        response = {"type": "response", "id": request["id"], "command": command, "success": True}
        if command == "get_state":
            if mode == "early-exit":
                return 7
            if mode == "invalid-json":
                print("this log was written to the wrong stream", flush=True)
                return 0
            if mode == "wrong-id":
                send({**response, "id": "unrelated"})
                return 0
            if mode == "timeout":
                time.sleep(30)
            if mode == "busy-stderr":
                for _ in range(512):
                    sys.stderr.write("x" * 1023 + "\n")
                sys.stderr.flush()
            if mode == "event":
                send({"type": "agent_start"})
            response["data"] = {"sessionId": "测试会话", "isStreaming": False, "messageCount": 0}
        elif command == "get_messages":
            response["data"] = {"messages": []}
            if mode == "command-error":
                response.update(success=False, error="fixture failure")
        else:
            response.update(success=False, error="unexpected fixture command")
        send(response)
    if mode == "shutdown-output":
        send({"type": "fixture_shutdown", "text": "x" * (128 * 1024)})
    return 0


if __name__ == "__main__":
    sys.stdin.reconfigure(encoding="utf-8")
    sys.stdout.reconfigure(encoding="utf-8", newline="\n")
    sys.stderr.reconfigure(encoding="utf-8", newline="\n")
    raise SystemExit(serve(sys.argv[1]))
