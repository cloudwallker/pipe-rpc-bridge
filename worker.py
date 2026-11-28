"""Fault fixture for the two state commands used by the Java RPC client."""

import argparse
import json
import signal
import sys
import time


MODES = (
    "normal", "event", "busy-stderr", "shutdown-output", "timeout", "early-exit",
    "invalid-json", "wrong-id", "command-error", "split-crlf", "invalid-utf8",
    "oversize", "truncated", "wrong-command", "missing-success", "invalid-success",
    "missing-messages", "invalid-streaming", "term-resistant", "late-exit",
)


def encode(record):
    return json.dumps(record, ensure_ascii=False, separators=(",", ":")).encode("utf-8")


def write_bytes(data):
    sys.stdout.buffer.write(data)
    sys.stdout.buffer.flush()


def send(record):
    write_bytes(encode(record) + b"\n")


def send_fragmented_state(response):
    # Send two complete frames and part of a third in one write. The last
    # byte starts a multibyte character whose continuation arrives later.
    events = b'{"type":"agent_start"}\r\n{"type":"turn_start"}\r\n'
    frame = encode(response) + b"\r\n"
    boundary = frame.index("测".encode("utf-8")) + 1
    write_bytes(events + frame[:boundary])
    time.sleep(0.05)
    write_bytes(frame[boundary:])


def send_state(mode, response):
    """Return an exit code for fixtures that close their output immediately."""
    if mode == "early-exit":
        return 7
    if mode == "invalid-json":
        write_bytes(b"this log was written to the wrong stream\n")
        return 0
    if mode == "truncated":
        write_bytes(b'{"type":"response","id":"1","data":')
        return 0
    if mode == "oversize":
        write_bytes(b"x" * (256 * 1024 + 1))
        return 0

    if mode in ("timeout", "term-resistant"):
        time.sleep(30)
    if mode == "busy-stderr":
        for _ in range(512):
            sys.stderr.write("x" * 1023 + "\n")
        sys.stderr.flush()
    if mode == "event":
        send({"type": "agent_start"})

    response["data"] = {"sessionId": "测试会话", "isStreaming": False, "messageCount": 0}
    if mode == "wrong-id":
        response["id"] = "unrelated"
    elif mode == "wrong-command":
        response["command"] = "get_messages"
    elif mode == "missing-success":
        del response["success"]
    elif mode == "invalid-success":
        response["success"] = "true"
    elif mode == "invalid-streaming":
        response["data"]["isStreaming"] = "false"

    if mode == "split-crlf":
        response["data"]["sessionId"] += "\u2028fragment"
        send_fragmented_state(response)
    elif mode == "invalid-utf8":
        # The invalid byte occurs inside a JSON string. A lossy decoder could
        # silently replace it and otherwise accept this response.
        write_bytes(encode(response).replace("测".encode("utf-8"), b"\xff") + b"\n")
    else:
        send(response)
    return None


def serve(mode):
    if mode == "term-resistant":
        signal.signal(signal.SIGTERM, signal.SIG_IGN)
    for line in sys.stdin:
        request = json.loads(line)
        command = request["type"]
        response = {"type": "response", "id": request["id"], "command": command, "success": True}
        if command == "get_state":
            exit_code = send_state(mode, response)
            if exit_code is not None:
                return exit_code
            continue

        if command == "get_messages":
            response["data"] = {"messages": []}
            if mode == "command-error":
                response.update(success=False, error="fixture failure")
            elif mode == "missing-messages":
                del response["data"]["messages"]
            elif mode == "split-crlf":
                response["data"]["messages"] = [{"role": "user"}, {"role": "assistant"}]
        else:
            response.update(success=False, error="unexpected fixture command")
        send(response)
    if mode == "shutdown-output":
        send({"type": "fixture_shutdown", "text": "x" * (128 * 1024)})
    return 7 if mode == "late-exit" else 0


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=MODES)
    args = parser.parse_args()
    sys.stdin.reconfigure(encoding="utf-8")
    sys.stdout.reconfigure(encoding="utf-8", newline="\n")
    sys.stderr.reconfigure(encoding="utf-8", newline="\n")
    raise SystemExit(serve(args.mode))
