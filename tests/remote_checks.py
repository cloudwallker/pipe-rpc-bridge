"""HTTP checks with independent device JVMs and ephemeral account bindings (Linux)."""
import concurrent.futures
import contextlib
import json
import os
from pathlib import Path
import secrets
import select
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request

ROOT = Path(__file__).resolve().parents[1]
CP = f"{ROOT}/target/classes:{ROOT}/target/lib/*"
CLIENT = urllib.request.build_opener(urllib.request.ProxyHandler({}))

FIXTURE = '''#!/usr/bin/env python3
import json, sys, time
from pathlib import Path
running = True
pending = []

def emit(record):
    print(json.dumps({"type":"response","id":record["id"],"command":record["type"],
                      "success":True,"data":{"isStreaming":running}}), flush=True)

for line in sys.stdin:
    record = json.loads(line)
    cmd = record["type"]
    if cmd == "get_state" and Path("stop-state-process").exists():
        sys.exit(0)
    if cmd == "prompt":
        print(json.dumps({"type": "response", "command": cmd, "id": record["id"], "success": True,
                          "data": {"disposition": "started"}}), flush=True)
        print(json.dumps({"type": "message_end", "message": {"role": "assistant", "stopReason": "stop",
                          "content": [{"type": "text", "text": record["message"]}]}}), flush=True)
        print(json.dumps({"type": "agent_settled", "aborted": False}), flush=True)
        continue
    if cmd == "get_state" and Path("send-events").exists():
        Path("send-events").unlink()
        for index in range(160):
            print(json.dumps({"type":"fixture_event","index":index}), flush=True)
            time.sleep(.004)
        Path("events-sent").write_text(str(index + 1))
    if cmd == "abort":
        with Path("cancellations").open("a", encoding="utf8") as f:
            f.write("cancelled\\n")
        running = False
    elif cmd != "get_state":
        sys.exit(9)
    if cmd == "get_state" and Path("hold").exists():
        pending.append(record)
        with Path("blocked").open("a", encoding="utf8") as f:
            f.write("x")
        if len(pending) == 2:
            deadline = time.monotonic() + 5
            while Path("hold").exists() and time.monotonic() < deadline:
                time.sleep(.01)
            for item in pending:
                emit(item)
            pending.clear()
    else:
        emit(record)
'''


class Server:
    def __init__(self, name, args, cwd, env, vm_args=()):
        self.proc = subprocess.Popen(["java", *vm_args, "-cp", CP, "bridge.rpc." + name, *args],
                                     cwd=cwd, env=env, text=True, stdout=subprocess.PIPE)
        try:
            if not select.select([self.proc.stdout], [], [], 12)[0]:
                raise RuntimeError("endpoint startup timed out")
            line = self.proc.stdout.readline().strip()
            if not line.startswith("listening="):
                raise RuntimeError("endpoint startup failed")
            self.port = int(line.split("=", 1)[1])
        except BaseException:
            self.close()
            raise

    def close(self):
        if self.proc.poll() is None:
            self.proc.terminate()
            try:
                self.proc.wait(timeout=6)
            except subprocess.TimeoutExpired:
                self.proc.kill()
                self.proc.wait()
        self.proc.stdout.close()


def http(port, path, token, status, method="GET", extra=None):
    headers = {"Authorization": "Bearer " + token}
    headers.update(extra or {})
    request = urllib.request.Request(f"http://127.0.0.1:{port}{path}", method=method, headers=headers)
    try:
        response = CLIENT.open(request, timeout=10)
    except urllib.error.HTTPError as error:
        response = error
    with response:
        data = json.load(response)
        if status is not None and response.status != status:
            raise AssertionError((method, path, response.status, status, data))
        return response.status, data


def check_limits(tmp, base, relay_port, account_key, get_state):
    def wait_for_two(device):
        marker = tmp / device / "blocked"
        deadline = time.monotonic() + 2
        while not marker.exists() or marker.stat().st_size < 2:
            if time.monotonic() >= deadline:
                raise AssertionError("two state requests did not reach " + device)
            time.sleep(.01)

    with concurrent.futures.ThreadPoolExecutor(4) as pool:
        pending = []
        holds = []
        try:
            for name in ("desk", "laptop"):
                hold = tmp / name / "hold"
                hold.touch()
                holds.append(hold)
                pending.extend(pool.submit(get_state, name) for _ in range(2))
                wait_for_two(name)
                _, data = http(relay_port, f"{base}/{name}/state", account_key, 429)
                assert data["error"].startswith("device" if name == "desk" else "account")
                assert get_state("studio")["isStreaming"]
        finally:
            for hold in holds:
                hold.unlink()
        for item in pending:
            assert item.result()["isStreaming"]
        assert get_state("desk")["isStreaming"]
    print("PASS device and account concurrency limits, other account responsive, capacity restored")


def run(tmp, real_pi):
    exe = real_pi or str(tmp / "local Pi")
    if not real_pi:
        Path(exe).write_text(FIXTURE, encoding="utf8")
        Path(exe).chmod(0o700)
    secrets_by_name = {name: secrets.token_urlsafe(32) for name in ("USER_A", "USER_B", "NODE_A", "NODE_A2", "NODE_B")}
    base = "/v1/devices"
    with contextlib.ExitStack() as cleanup:
        config = {"accounts": [], "devices": []}
        servers = {}
        for owner, key in [("account-a", "USER_A"), ("account-b", "USER_B")]:
            config["accounts"].append({"id": owner, "credentialEnv": key})
        def device(name, key, port=0):
            folder = tmp / name
            folder.mkdir(exist_ok=True)
            env = dict(os.environ, PI_DEVICE_CREDENTIAL=secrets_by_name[key],
                       PI_CODING_AGENT_DIR=str(folder / "config"))
            server = Server("DeviceEndpoint", [name, str(port), exe], folder, env)
            cleanup.callback(server.close)
            return server
        for name, owner, key in [("desk", "account-a", "NODE_A"), ("laptop", "account-a", "NODE_A2"),
                                 ("studio", "account-b", "NODE_B")]:
            servers[name] = device(name, key)
            config["devices"].append({"id": name, "owner": owner, "credentialEnv": key,
                                      "baseUrl": f"http://127.0.0.1:{servers[name].port}"})
        bindings = tmp / "bindings.json"
        bindings.write_text(json.dumps(config), encoding="utf8")
        relay = Server("AccountRelay", [str(bindings), "0"], tmp, dict(os.environ, **secrets_by_name))
        cleanup.callback(relay.close)
        a, b = secrets_by_name["USER_A"], secrets_by_name["USER_B"]
        call = lambda path, key, code, method="GET": http(relay.port, path, key, code, method)[1]
        assert call(base, a, 200) == ["desk", "laptop"]
        assert call(base, b, 200) == ["studio"]
        call(base, secrets_by_name["NODE_B"], 401)
        call(base, "invalid", 401)
        print("PASS remote account inventory and independent credential roles")
        names = ["desk", "laptop", "studio"]
        def get_state(name):
            return call(f"{base}/{name}/state", b if name == "studio" else a, 200)
        with concurrent.futures.ThreadPoolExecutor(3) as pool:
            states = dict(zip(names, pool.map(get_state, names)))
        assert len({s["session"] for s in states.values()}) == 3
        assert all(s["device"] == n for n, s in states.items())
        abort = lambda name, epoch: f"{base}/{name}/sessions/{epoch}/abort"
        desk_abort = abort("desk", states["desk"]["session"])
        call(f"{base}/desk/state", b, 404)
        http(relay.port, desk_abort, b, 404, "POST", {"X-Account": "account-a"})
        http(servers["desk"].port, desk_abort, a, 401, "POST")
        http(servers["desk"].port, desk_abort, secrets_by_name["NODE_B"], 401, "POST")
        call(abort("laptop", states["desk"]["session"]), a, 409, "POST")
        call(f"{base}/desk/prompt", a, 404, "POST")
        print("PASS cross-account, wrong-device and stale-session denial")
        if not real_pi:
            (tmp / "desk/send-events").touch()
            assert get_state("desk") == states["desk"]
            assert (tmp / "desk/events-sent").read_text() == "160"
            assert get_state("desk") == states["desk"]
            print("PASS standalone device drained 160 events and answered subsequent state in the same session")
            check_limits(tmp, base, relay.port, a, get_state)
        with concurrent.futures.ThreadPoolExecutor(2) as pool:
            attempts = list(pool.map(lambda _: http(relay.port, desk_abort, a, None, "POST")[0], range(2)))
        assert sorted(attempts) == [200, 409], attempts
        if not real_pi:
            assert (tmp / "desk/cancellations").read_text().splitlines() == ["cancelled"]
            assert not get_state("desk")["isStreaming"]
            assert all(get_state(n)["isStreaming"] for n in ("laptop", "studio"))
            assert all(not (tmp / n / "cancellations").exists() for n in ("laptop","studio"))
        print("PASS session-scoped abort and concurrent duplicate suppression")
        if not real_pi:
            (tmp / "desk/stop-state-process").touch()
            state = get_state("desk")
            assert state["session"] == states["desk"]["session"] and state["stateProbeUnavailable"] is True
            assert state["isStreaming"] is False
            result = subprocess.run([sys.executable, str(ROOT / "scripts/pi-task.py"),
                                     "--relay", f"http://127.0.0.1:{relay.port}", "--device", "desk", "run"],
                                    input="sample text", capture_output=True, text=True, timeout=15,
                                    env=dict(os.environ, PI_ACCOUNT_CREDENTIAL=a), check=True)
            assert result.stdout.strip() == "sample text"
            (tmp / "desk/stop-state-process").unlink()
            print("PASS new CLI task after the state Pi exits: same epoch, degraded probe, independent Pi result")
        old_port = servers["desk"].port
        servers["desk"].close()
        call(f"{base}/desk/state", a, 502)
        assert get_state("studio")["session"] == states["studio"]["session"]
        servers["desk"] = device("desk", "NODE_A", old_port)
        assert get_state("desk")["session"] != states["desk"]["session"]
        call(desk_abort, a, 409, "POST")
        if not real_pi:
            assert get_state("desk")["isStreaming"]
            assert (tmp / "desk/cancellations").read_text().splitlines() == ["cancelled"]
        print("PASS offline isolation, reconnect fencing and stale abort rejection")


if __name__ == "__main__":
    if len(sys.argv) > 2:
        raise SystemExit("usage: python3 tests/remote_checks.py [pi-executable]")
    with tempfile.TemporaryDirectory(prefix="rpc-control-") as tmp:
        run(Path(tmp), str(Path(sys.argv[1]).absolute()) if len(sys.argv) == 2 else None)
