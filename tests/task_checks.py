"""Simultaneous account-scoped text tasks on two real Pi devices (Linux)."""
import argparse
import contextlib
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
import json
import os
from pathlib import Path
import secrets
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
from uuid import uuid4

from remote_checks import CLIENT, ROOT, Server


def request(port, path, token, expected, method="GET", body=None, extra=None):
    headers = {"Authorization": "Bearer " + token}
    if body is not None:
        headers["Content-Type"] = "application/json"
    headers.update(extra or {})
    raw = json.dumps(body, ensure_ascii=False).encode() if body is not None else None
    req = urllib.request.Request(f"http://127.0.0.1:{port}{path}", data=raw, method=method, headers=headers)
    try:
        response = CLIENT.open(req, timeout=10)
    except urllib.error.HTTPError as error:
        response = error
    with response:
        payload = json.load(response)
        assert response.status == expected, (method, path, response.status, expected, payload)
        return payload


def wait_for(predicate, description):
    deadline = time.monotonic() + 18
    while time.monotonic() < deadline:
        value = predicate()
        if value:
            return value
        time.sleep(.035)
    raise AssertionError("Timed out waiting for " + description)


@dataclass
class Device:
    name: str
    work: Path
    account_key: str
    device_key: str
    relay: int
    epoch: str = ""

    def read_epoch(self):
        self.epoch = request(self.relay, f"/v1/devices/{self.name}/state", self.account_key, 200)["session"]

    def path(self, task_id):
        return f"/v1/devices/{self.name}/sessions/{self.epoch}/tasks/{task_id}"

    def calls(self):
        log = self.work / "calls.jsonl"
        return [json.loads(line) for line in log.read_text().splitlines()] if log.exists() else []


class Task:
    def __init__(self, device, task_id, left, right):
        self.device = device
        self.task_id = task_id
        self.path = device.path(task_id)
        self.tag = secrets.token_hex(4)
        self.prompt = f"工单 {self.tag}：计算 {left} 加 {right}。"
        self.answer = f"{self.tag} progress; sum = {left + right}."

    def call(self, suffix, method="GET", code=200, body=None):
        data = request(self.device.relay, self.path + suffix, self.device.account_key, code, method, body)
        if code in (200, 202):
            assert (data["device"], data["session"], data["task"]) == (self.device.name, self.device.epoch, self.task_id)
        return data

    def submit(self):
        return self.call("", "PUT", 202, {"prompt": self.prompt})

    def release(self):
        (self.device.work / (self.tag + ".release")).touch()

    def page(self, after):
        data = self.call("/events?after=" + str(after))
        entries = data["events"]
        assert not data["lost"], "Small job unexpectedly lost events"
        assert [e["seq"] for e in entries] == list(range(after + 1, after + len(entries) + 1))
        assert data["next"] == after + len(entries)
        return data

    def first_text_page(self):
        def poll():
            page = self.page(0)
            return page if self.tag in "".join(e.get("text", "") for e in page["events"]) else None
        page = wait_for(poll, "a device-specific text delta before completion")
        assert page["state"] == "running"
        running = self.call("/result")
        assert running["state"] == "running" and "text" not in running
        return page

    def wait_terminal(self, state):
        def poll():
            result = self.call("/result")
            if result["state"] in ("queued", "running"):
                return None
            assert result["state"] == state, (state, result)
            return result
        return wait_for(poll, state)

    def check_finished(self, first_page, other_tag):
        result = self.wait_terminal("succeeded")
        assert result["text"] == self.answer
        # Use a new HTTP request and only the saved cursor after a client disconnect.
        cursor = first_page["next"]
        observed = list(first_page["events"])
        while True:
            page = self.page(cursor)
            observed.extend(page["events"])
            cursor = page["next"]
            if not page["more"]:
                break
        assert "".join(event.get("text", "") for event in observed) == self.answer
        assert "FIXTURE_PRIVATE" not in json.dumps(observed)
        assert other_tag not in json.dumps([observed, result])
        assert not self.page(cursor)["events"]
        return result


def task_cli(account, *args, prompt=""):
    client = [sys.executable, str(ROOT / "scripts/pi-task.py"), "--relay", f"http://127.0.0.1:{account.relay}"]
    return subprocess.run([*client, *args], input=prompt, encoding="utf-8", capture_output=True,
                          timeout=12, env=dict(os.environ, PI_ACCOUNT_CREDENTIAL=account.account_key,
                                               no_proxy="127.0.0.1"))


def concurrent_submit(tasks):
    barrier = threading.Barrier(len(tasks))
    def submit(task):
        barrier.wait(timeout=5)
        device = task.device
        reply = task_cli(device, "--device", device.name, "submit", "--session", device.epoch,
                         "--task", task.task_id, prompt=task.prompt)
        assert reply.returncode == 0, reply.returncode
        ack = json.loads(reply.stdout)
        assert (ack["device"], ack["session"], ack["task"]) == (device.name, device.epoch, task.task_id)
        return ack
    with ThreadPoolExecutor(len(tasks)) as clients:
        submitted = list(clients.map(submit, tasks))
    assert all(item["state"] in ("queued", "running") for item in submitted)


def check_client(task, resume_after):
    device = task.device
    for args, prompt, after in ((["run", "--session", device.epoch, "--task", task.task_id], task.prompt, 0),
                                (["watch", device.epoch, task.task_id, "--after", str(resume_after)], "", resume_after)):
        result = task_cli(device, "--device", device.name, *args, prompt=prompt)
        assert result.returncode == 0 and result.stdout == task.answer + "\n", result.returncode
        handle, *lines = result.stderr.splitlines()
        assert handle == f"device={device.name} session={device.epoch} task={task.task_id}"
        events = [json.loads(line) for line in lines]
        assert events == task.page(after)["events"]
        assert any(e["kind"] == "text" for e in events)
    assert [x["input"] for x in device.calls()] == [task.prompt]
    print("PASS CLI idempotent run and cursor-based watch: correct task handle, progress on stderr, exact answer on stdout", flush=True)


def setup_device(cleanup, name, credentials, root, executable, server_type, port=0, *, hold_ms=30000):
    work = root / name
    work.mkdir(exist_ok=True)
    wrapper = work / "fixture-pi"
    # The operator-owned test executable selects only a local model; user input travels on stdin.
    wrapper.write_text(
        "#!/usr/bin/env python3\nimport os, sys\n"
        + "os.environ['TASK_MODEL_DIR'] = " + repr(str(work)) + "\n"
        + "os.environ['TASK_MODEL_HOLD_MS'] = " + repr(str(hold_ms)) + "\n"
        + "pi = " + repr(executable) + "\n"
        + "extension = " + repr(str(ROOT / "tests/task_model.ts")) + "\n"
        + "os.execv(pi, [pi, *sys.argv[1:], '-e', extension, '--provider', 'local-task', '--model', 'arithmetic'])\n"
    )
    wrapper.chmod(0o700)
    env = {"HOME": str(work), "PATH": os.environ["PATH"], "LANG": "C.UTF-8",
           "PI_CODING_AGENT_DIR": str(work / "config"), "PI_DEVICE_CREDENTIAL": credentials}
    node = server_type("DeviceEndpoint", [name, str(port), str(wrapper)], work, env)
    cleanup.callback(node.close)
    return node


def run(root, executable, isolated):
    server_type = Server
    if isolated:
        from task_namespace import IsolatedDeviceServer
        server_type = IsolatedDeviceServer
    with contextlib.ExitStack() as cleanup:
        accounts, bindings, keys, devices, servers = [], [], {}, [], []
        for name in ("desk", "studio"):
            account, node = "USER_" + name.upper(), "NODE_" + name.upper()
            keys[account], keys[node] = secrets.token_urlsafe(32), secrets.token_urlsafe(32)
            server = setup_device(cleanup, name, keys[node], root, executable, server_type)
            servers.append(server)
            accounts.append({"id": name + "-owner", "credentialEnv": account})
            bindings.append({"id": name, "owner": name + "-owner", "credentialEnv": node,
                             "baseUrl": f"http://127.0.0.1:{server.port}"})
            devices.append(Device(name, root / name, keys[account], keys[node], 0))
        if isolated:
            assert len({servers[0].network_identity, servers[1].network_identity,
                        os.readlink("/proc/self/ns/net")}) == 3
            print("PASS device networks: two separate Linux network namespaces and a third relay namespace", flush=True)

        registry = root / "bindings.json"
        registry.write_text(json.dumps({"accounts": accounts, "devices": bindings}))
        relay = Server("AccountRelay", [str(registry), "0"], root, dict(os.environ, **keys))
        cleanup.callback(relay.close)
        for device in devices:
            device.relay = relay.port
            device.read_epoch()
        a, b = devices
        assert a.epoch != b.epoch
        shared = str(uuid4())
        one, two = Task(a, shared, 19, 23), Task(b, shared, 203, 71)
        assert one.tag != two.tag
        concurrent_submit([one, two])
        first_a, first_b = one.first_text_page(), two.first_text_page()
        for task in (one, two):
            calls = task.device.calls()
            assert len(calls) == 1 and calls[0]["input"] == task.prompt
            assert task.tag in json.dumps(task.page(0)["events"])
        assert a.calls()[0]["pid"] != b.calls()[0]["pid"]
        print("PASS two live Pi processes: simultaneous submissions with the same task ID expose separate progress before release", flush=True)

        for owner, other in [(one, two), (two, one)]:
            for suffix, method, body in (("", "PUT", {"prompt": owner.prompt}), ("/events?after=0", "GET", None),
                                         ("/result", "GET", None), ("/cancel", "POST", None)):
                denied = request(relay.port, other.path + suffix, owner.device.account_key, 404, method, body,
                                 {"X-Account": other.device.name + "-owner"})
                assert other.tag not in json.dumps(denied)
        print("PASS cross-account submit, event read, result read and cancel denied in both directions", flush=True)

        assert one.submit()["state"] == "running"
        one.call("", "PUT", 409, {"prompt": two.prompt})
        one.call("/events?after=0&after=1", code=400)
        one.call("/result?after=0", code=400)
        new_path = a.path(str(uuid4()))
        for invalid in ({"prompt": "  "}, {"prompt": "!pwd"}, {"prompt": "/new"},
                        {"prompt": one.prompt, "tools": ["read"]}, {"prompt": "x" * 2049}):
            request(relay.port, new_path, a.account_key, 400, "PUT", invalid)
        request(relay.port, new_path, a.account_key, 429, "PUT", {"prompt": one.prompt})
        one.release()
        two.release()
        for task, first, peer in ((one, first_a, two), (two, first_b, one)):
            expected = task.check_finished(first, peer.tag)
            device = task.device
            visible = task_cli(device, "devices")
            assert visible.returncode == 0 and json.loads(visible.stdout) == [device.name]
            args = ("--device", device.name, "result", device.epoch, task.task_id)
            own = task_cli(device, *args)
            assert own.returncode == 0 and json.loads(own.stdout) == expected
            denied = task_cli(peer.device, *args)
            assert denied.returncode == 1 and not denied.stdout and "HTTP 404" in denied.stderr
        print("PASS CLI devices, nonblocking submit and one-shot result: each account sees its own device and answer; peer result returns 404", flush=True)
        assert one.submit()["state"] == "succeeded"
        assert [x["input"] for x in a.calls()] == [one.prompt]
        assert [x["input"] for x in b.calls()] == [two.prompt]
        print("PASS both exact final answers and complete resumed event streams match their input; private model blocks excluded", flush=True)
        print("PASS same-ID retries invoke the model once, conflicting payloads rejected, invalid submissions never dispatched", flush=True)
        check_client(one, first_a["next"])

        three, four = Task(a, str(uuid4()), 13, 7), Task(b, str(uuid4()), 29, 31)
        concurrent_submit([three, four])
        three.first_text_page()
        first_four = four.first_text_page()
        for suffix in ("/result", "/events"):
            request(relay.port, a.path(four.task_id) + suffix, a.account_key, 404)
        three.call("/cancel", "POST")
        three.wait_terminal("cancelled")
        assert four.call("/result")["state"] == "running"
        four.release()
        four.check_finished(first_four, three.tag)
        assert [x["input"] for x in a.calls()] == [one.prompt, three.prompt]
        assert [x["input"] for x in b.calls()] == [two.prompt, four.prompt]
        print("PASS task-scoped cancellation stops one Pi while its peer continues and returns its own exact answer", flush=True)

        # Change the relay registry while preserving both devices, their epochs and their retained tasks.
        relay_port = relay.port
        relay.close()
        bindings[0]["owner"] = accounts[1]["id"]
        registry.write_text(json.dumps({"accounts": accounts, "devices": bindings}))
        relay = Server("AccountRelay", [str(registry), str(relay_port)], root, dict(os.environ, **keys))
        cleanup.callback(relay.close)
        assert a.name in request(relay.port, "/v1/devices", b.account_key, 200)
        assert a.name not in request(relay.port, "/v1/devices", a.account_key, 200)
        assert request(relay.port, "/v1/devices/desk/state", b.account_key, 200)["session"] == a.epoch
        for suffix in ("/events", "/result"):
            request(relay.port, one.path + suffix, a.account_key, 404)
            request(relay.port, one.path + suffix, b.account_key, 404)
            denied = request(relay.port, one.path + suffix, b.account_key, 404,
                             extra={"X-Pi-Principal": accounts[0]["id"]})
            assert one.tag not in json.dumps(denied)
        assert four.call("/result")["text"] == four.answer
        print("PASS reassigned device retains task ownership; neither the former owner's route nor a forged principal exposes its history", flush=True)

        relay.close()
        bindings[0]["owner"] = accounts[0]["id"]
        registry.write_text(json.dumps({"accounts": accounts, "devices": bindings}))
        relay = Server("AccountRelay", [str(registry), str(relay_port)], root, dict(os.environ, **keys))
        cleanup.callback(relay.close)
        assert one.call("/result")["text"] == one.answer
        old_port = servers[0].port
        servers[0].close()
        setup_device(cleanup, a.name, a.device_key, root, executable, server_type, old_port)
        old_epoch = a.epoch
        a.read_epoch()
        assert a.epoch != old_epoch
        for suffix, method, body in (("/result", "GET", None), ("/events", "GET", None), ("/cancel", "POST", None),
                                     ("", "PUT", {"prompt": one.prompt})):
            request(relay.port, one.path + suffix, a.account_key, 409, method, body)
        request(relay.port, a.path(shared) + "/result", a.account_key, 404)
        assert four.call("/result")["text"] == four.answer
        assert len(a.calls()) == 2
        print("PASS restarted device fences old task requests; peer result survives and old tasks are never replayed", flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("pi", type=Path)
    parser.add_argument("--isolated-devices", action="store_true")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="pi-tasks-") as temporary:
        run(Path(temporary), str(args.pi.absolute()), args.isolated_devices)
