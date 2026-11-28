"""Run deterministic checks for one Java session; optionally verify an installed Pi executable."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time


def send(record):
    print(json.dumps(record), flush=True)


def serve_admission():
    held = []

    def respond(request):
        send({"type": "response", "id": request["id"], "command": request["type"], "success": True,
              "data": {"isStreaming": False}})

    for line in sys.stdin:
        request = json.loads(line)
        if request["type"] == "abort":
            with Path("received").open("a") as audit:
                audit.write("abort\n")
            if not Path("drop-ack").exists():
                respond(request)
        elif request["type"] == "get_state":
            if not request.get("hold"):
                respond(request)
                continue
            held.append(request)
            if len(held) == request["batchSize"]:
                send({"type": "batch_held", "count": len(held)})
                deadline = time.monotonic() + 10
                while not Path("release").exists():
                    if time.monotonic() >= deadline:
                        raise TimeoutError("batch release not received")
                    time.sleep(.01)
                for pending in held:
                    respond(pending)
                held.clear()
        else:
            raise ValueError("unexpected fixture command")


def serve(mode):
    if mode == "admission":
        serve_admission()
        return
    if mode == "blocked-stdin":
        time.sleep(20)
        return
    if mode == "overflow":
        request = json.loads(input())
        for index in range(129):
            send({"type": "fixture_event", "index": index})
        return
    if mode == "disconnect":
        for _ in range(4):
            json.loads(input())
        return
    if mode != "reverse":
        raise ValueError("unknown fixture")

    # No response is sent until all eight caller threads reach the same process.
    batch = [json.loads(input()) for _ in range(8)]
    for sequence, request in enumerate(reversed(batch)):
        send({"type": "fixture_event", "sequence": sequence, "responseId": request["id"]})
        send({"type": "response", "id": request["id"], "command": request["type"], "success": True,
              "data": {"probe": request["probe"], "arrival": len(batch) - 1 - sequence}})
    for _ in sys.stdin:
        raise ValueError("unexpected additional request")


def run():
    root = Path(__file__).resolve().parents[1]
    os.chdir(root)
    subprocess.run(["bash", "build.sh"], check=True)
    classes = Path("target/session-test-classes")
    classes.mkdir(exist_ok=True)
    cp = "target/classes:target/lib/*"
    subprocess.run(["javac", "--release", "17", "-encoding", "UTF-8", "-cp", cp,
                    "-d", str(classes), "tests/SessionChecks.java", "tests/DeviceAdmissionChecks.java"], check=True)
    subprocess.run(["java", "-cp", f"{classes}:{cp}", "SessionChecks"], timeout=30, check=True)
    with tempfile.TemporaryDirectory() as temporary:
        subprocess.run(["java", "-cp", f"{classes}:{cp}", "bridge.rpc.DeviceAdmissionChecks", temporary],
                       timeout=25, check=True)
    if len(sys.argv) == 2:
        with tempfile.TemporaryDirectory() as config:
            subprocess.run(["java", "-cp", f"{classes}:{cp}", "SessionChecks", sys.argv[1]],
                           env=dict(os.environ, PI_CODING_AGENT_DIR=config), timeout=20, check=True)


if __name__ == "__main__":
    if len(sys.argv) == 3 and sys.argv[1] == "--worker":
        serve(sys.argv[2])
    elif len(sys.argv) <= 2:
        run()
    else:
        raise SystemExit("usage: python3 tests/session_checks.py [pi-executable]")
