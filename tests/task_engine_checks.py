"""Exercise task boundaries with a deterministic JSONL subprocess."""
from pathlib import Path
import json
import os
import subprocess
import sys
import tempfile
import time

ROOT = Path(__file__).resolve().parents[1]


def send(kind, **fields):
    print(json.dumps(dict(type=kind, **fields)), flush=True)


def reply(command, **fields):
    send("response", id=command["id"], command=command["type"], **fields)


def worker(directory):
    cmd = json.loads(input())
    assert cmd["type"] == "prompt"
    mode = cmd["message"]
    with (directory / "launches").open("a") as log:
        print(mode, file=log)
    if mode == "reject":
        reply(cmd, success=False, error="internal-only")
        return

    if mode in ("late-start", "lost-start", "lost-start-settled"):
        (directory / (mode + ".ready")).touch()
        abort = json.loads(input())
        assert abort["type"] == "abort"
        (directory / (mode + ".received")).touch()
        if mode == "late-start":
            reply(cmd, success=True, data={"disposition": "started"})
        reply(abort, success=True)
        if mode == "lost-start":
            time.sleep(12)
        else:
            send("agent_settled", aborted=True)
        return

    reply(cmd, success=True, data={"disposition": "started"})
    send("agent_start")
    send("message_end", message={"role": "system", "content": "internal-only"})
    send("message_start", message={"role": "assistant"})
    send("message_update", assistantMessageEvent={"type": "thinking_delta", "delta": "internal-only"})
    if mode == "never-settles":
        pid_file = directory / "starting.pid"
        pid_file.write_text(str(os.getpid()))
        pid_file.replace(directory / "waiting.pid")
        time.sleep(140)
        return
    reason = "stop"
    if mode in ("hold", "lost-abort"):
        (directory / (mode + ".ready")).touch()
        cancel = json.loads(input())
        assert cancel["type"] == "abort"
        with (directory / "aborts").open("a") as log:
            print(mode, file=log)
        if mode == "lost-abort":
            # Remain connected. The engine must bound its wait for settlement.
            time.sleep(12)
            return
        reply(cancel, success=True)
        send("agent_settled", aborted=True)
        return
    if mode == "error":
        reason = "error"
    if mode == "ring":
        text = "x" * 170
        for char in text:
            send("message_update", assistantMessageEvent={"type": "text_delta", "delta": char})
            time.sleep(.003)
    elif mode == "unicode":
        text = "文" * 255 + "🚀" + "界" * 258
        for part in ("文" * 255 + "\ud83d", "\ude80" + "界" * 258):
            send("message_update", assistantMessageEvent={"type": "text_delta", "delta": part})
    elif mode in ("large", "large-final"):
        text = "x" * 8193
        if mode == "large":
            send("message_update", assistantMessageEvent={"type": "text_delta", "delta": text})
    else:
        text = mode
    send("message_end", message={"role": "assistant", "stopReason": reason, "errorMessage": "internal-only",
                                 "content": [{"type": "thinking", "thinking": "internal-only"},
                                             {"type": "text", "text": text}]})
    if mode != "eof":
        send("agent_settled", aborted=False)


def run(deadline_only=False):
    subprocess.run(["bash", "build.sh"], cwd=ROOT, check=True)
    cp = f"{ROOT}/target/classes:{ROOT}/target/lib/*"
    with tempfile.TemporaryDirectory(prefix="pi-task-engine-") as folder:
        subprocess.run(["javac", "--release", "17", "-encoding", "UTF-8", "-cp", cp, "-d", folder,
                        str(ROOT / "tests/TaskEngineChecks.java"), str(ROOT / "tests/ReceiveDeadlineChecks.java")], check=True)
        args = ["java", "-cp", folder + ":" + cp, "bridge.rpc.TaskEngineChecks", folder, str(Path(__file__).resolve())]
        if deadline_only:
            args.append("--deadline")
        subprocess.run(args, timeout=135 if deadline_only else 45, check=True)
        if not deadline_only:
            subprocess.run(["java", "-cp", folder + ":" + cp, "bridge.rpc.ReceiveDeadlineChecks"],
                           timeout=25, check=True)


if __name__ == "__main__":
    if len(sys.argv) == 3 and sys.argv[1] == "--worker":
        worker(Path(sys.argv[2]))
    elif len(sys.argv) == 1:
        run()
    elif sys.argv[1:] == ["--deadline"]:
        run(deadline_only=True)
    else:
        raise SystemExit("usage: python3 tests/task_engine_checks.py [--deadline]")
