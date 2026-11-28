#!/usr/bin/env python3
"""Fixed two-command RPC fixture with one detached descendant."""

import json
import os
import signal
import subprocess
import sys
import time
from pathlib import Path


def main():
    directory = Path(__file__).parent
    if sys.argv[1:] == ["--leaf"]:
        signal.signal(signal.SIGTERM, signal.SIG_IGN)
        (directory / "leaf-ready").touch()
        deadline = time.monotonic() + 30
        while time.monotonic() < deadline:
            if (directory / "cooperative").exists() and (directory / "continue").exists():
                return
            time.sleep(0.05)
        return

    leaf = subprocess.Popen(
        [sys.executable, "-I", __file__, "--leaf"],
        start_new_session=True, stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    )
    pids = {"jvm": os.getppid(), "worker": os.getpid(), "leaf": leaf.pid}
    pending = directory / "pids.tmp"
    pending.write_text(json.dumps(pids), encoding="utf-8")
    pending.rename(directory / "pids.json")
    for line in sys.stdin:
        request = json.loads(line)
        deadline = time.monotonic() + 15
        while not (directory / "continue").exists():
            if time.monotonic() >= deadline:
                raise TimeoutError("Fixture was not released")
            time.sleep(0.025)
        results = {"get_state": {"isStreaming": False}, "get_messages": {"messages": []}}
        print(json.dumps({
            "type": "response", "command": request["type"], "id": request["id"],
            "success": True, "data": results[request["type"]],
        }), flush=True)
    if (directory / "cooperative").exists():
        leaf.wait(timeout=3)


if __name__ == "__main__":
    main()
