"""Run an offline scripted model through the installed Pi agent and its real tool loop (Linux)."""
import os
import json
import queue
import secrets
import select
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import threading
from contextlib import closing, contextmanager
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
PROMPT = "Record the fixed receipt."


@contextmanager
def child(command, work, env, **pipes):
    proc = subprocess.Popen(command, cwd=work, env=env, start_new_session=True, **pipes)
    try:
        yield proc
    finally:
        # Each fixture owns an isolated process group, including the direct Java/Pi pair.
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        proc.wait(timeout=4)
        for stream in (proc.stdin, proc.stdout, proc.stderr):
            if stream is not None:
                stream.close()


def require(condition, message):
    if not condition:
        raise AssertionError(message)


def fixed_request(raw, kind):
    expected = {"id": "1", "type": "prompt", "message": PROMPT} if kind == "prompt" else {"id": "2", "type": "abort"}
    require(json.loads(raw) == expected, "unexpected fixture request")
    return raw


def connect_fixture(address, forward_abort):
    # This private fixture accepts only the scripted prompt and optional abort.
    with socket.socket(socket.AF_UNIX) as sock:
        sock.connect(address)
        sock.sendall(fixed_request(sys.stdin.buffer.readline(), "prompt"))
        inputs = [sock, sys.stdin.buffer] if forward_abort else [sock]
        while True:
            readable, _, _ = select.select(inputs, [], [], 15)
            require(readable, "fixture connection timed out")
            if sys.stdin.buffer in readable:
                sock.sendall(fixed_request(sys.stdin.buffer.readline(), "abort"))
                inputs.remove(sys.stdin.buffer)
            if sock in readable:
                chunk = sock.recv(8192)
                if not chunk:
                    return
                sys.stdout.buffer.write(chunk)
                sys.stdout.buffer.flush()


def client_result(client, release=None):
    out, _ = client.communicate(input=release, timeout=20)
    require(client.returncode == 0, f"Java receiver exited {client.returncode}")
    status, separator, call_id = out.decode().strip().partition(" id=")
    require(separator and call_id and "\n" not in call_id, "missing Java receiver result")
    return status.removeprefix("client="), call_id


def drain(lines, stream):
    try:
        for line in stream:
            lines.put(line)
    finally:
        lines.put(None)


def disconnected(pi, java, work, env, checkpoint, cancel):
    address = str(work / "channel")
    connector = [sys.executable, str(Path(__file__).resolve()), "--connect-test", address, "abort" if cancel else "observe"]
    with socket.socket(socket.AF_UNIX) as server:
        server.bind(address)
        server.listen(1)
        server.settimeout(12)
        with child(pi, work, env, stdin=subprocess.PIPE, stdout=subprocess.PIPE) as agent, \
                child(java + connector, work, env, stdout=subprocess.PIPE) as client:
            lines = queue.Queue()
            reader = threading.Thread(target=drain, args=(lines, agent.stdout), daemon=True)
            reader.start()
            socket_client, _ = server.accept()
            dropped = False
            outcome = None
            ended = None
            with socket_client:
                socket_client.settimeout(12)
                with socket_client.makefile("rb") as stream:
                    agent.stdin.write(fixed_request(stream.readline(), "prompt"))
                agent.stdin.flush()
                while True:
                    line = lines.get(timeout=15)
                    require(line is not None, "Pi closed before settlement")
                    frame = json.loads(line)
                    if not dropped:
                        socket_client.sendall(line)
                    at_checkpoint = (frame["type"] == "tool_execution_update"
                                     and frame["partialResult"]["details"]["checkpoint"] == checkpoint)
                    if at_checkpoint or (checkpoint == "terminal" and frame["type"] == "tool_execution_end"):
                        require(not dropped, "duplicate disconnect checkpoint")
                        require((work / "receipt").exists() == (checkpoint != "before"), "wrong effect at disconnect")
                        if cancel:
                            with socket_client.makefile("rb") as stream:
                                agent.stdin.write(fixed_request(stream.readline(), "abort"))
                            agent.stdin.flush()
                        socket_client.shutdown(socket.SHUT_RDWR)
                        socket_client.close()
                        dropped = True
                        outcome = client_result(client)
                        expected = "REPORTED_SUCCESS" if checkpoint == "terminal" else "UNKNOWN"
                        require(outcome[0] == expected, "wrong controller state after disconnect")
                        if not cancel and at_checkpoint:
                            (work / (checkpoint + ".release")).touch()
                    if frame["type"] == "tool_execution_end":
                        require(dropped and frame["isError"] is cancel, "unexpected endpoint tool outcome")
                        ended = frame["toolCallId"]
                    if frame["type"] == "agent_settled":
                        require(dropped and frame["aborted"] is cancel and ended == outcome[1], "unexpected settlement")
                        break
            agent.stdin.close()
            require(agent.wait(timeout=5) == 0, "endpoint failed")
            reader.join(timeout=3)
            require(not reader.is_alive(), "endpoint stdout remained open")
            return outcome


def remote_cancel(receiver, pi, work, env):
    from remote_checks import Server, http

    keys = {name: secrets.token_urlsafe(32) for name in ("OWNER", "OTHER", "DEVICE")}
    with child(receiver + pi, work, dict(env, PI_DEVICE_CREDENTIAL=keys["DEVICE"]),
               stdin=subprocess.PIPE, stdout=subprocess.PIPE) as client:
        require(select.select([client.stdout], [], [], 15)[0], "active tool checkpoint timed out")
        prefix, _, port = client.stdout.readline().decode().strip().partition("=")
        require(prefix == "listening" and port.isdigit(), "missing active device HTTP listener")
        config = {"accounts": [{"id": "owner", "credentialEnv": "OWNER"}, {"id": "other", "credentialEnv": "OTHER"}],
                  "devices": [{"id": "desk", "owner": "owner", "credentialEnv": "DEVICE",
                               "baseUrl": "http://127.0.0.1:" + port}]}
        path = work / "bindings.json"
        path.write_text(json.dumps(config))
        with closing(Server("AccountRelay", [str(path), "0"], work, dict(env, **keys))) as relay:
            state = "/v1/devices/desk/state"
            active = http(relay.port, state, keys["OWNER"], 200)[1]
            require(active["device"] == "desk" and active["isStreaming"] is True, "expected active Pi")
            abort = "/v1/devices/desk/sessions/" + active["session"] + "/abort"
            http(relay.port, abort, keys["OTHER"], 404, "POST")
            require(not (work / "cancel-observed").exists() and not (work / "receipt").exists(),
                    "wrong account affected active tool")
            accepted = http(relay.port, abort, keys["OWNER"], 200, "POST")[1]
            require(accepted == {"accepted": True, "device": "desk", "session": active["session"]}, "wrong cancel target")
            http(relay.port, abort, keys["OWNER"], 409, "POST")
            idle = http(relay.port, state, keys["OWNER"], 200)[1]
            require(idle == dict(active, isStreaming=False), "expected same Pi after cancellation")
        return client_result(client, b"\n")


def test_case(pi, java, mode, checkpoint):
    with tempfile.TemporaryDirectory() as temporary:
        work = Path(temporary)
        env = {"PATH": os.environ["PATH"], "LANG": "C.UTF-8", "HOME": temporary,
               "PI_CODING_AGENT_DIR": str(work / "config")}
        for gate in ("before", "after"):
            if mode == "complete" or gate != checkpoint:
                (work / (gate + ".release")).touch()
        receiver = java + [mode, checkpoint]
        cancelled = mode in ("cancel", "cancel-disconnect", "remote-cancel")
        if mode == "remote-cancel":
            status, call_id = remote_cancel(receiver, pi, work, env)
            require(status == "REPORTED_ERROR", "wrong tool result after remote cancellation")
        elif mode in ("disconnect", "cancel-disconnect"):
            status, call_id = disconnected(pi, receiver, work, env, checkpoint, cancelled)
        else:
            with child(receiver + pi, work, env, stdout=subprocess.PIPE) as client:
                status, call_id = client_result(client)
            expected = "REPORTED_ERROR" if mode == "cancel" else "REPORTED_SUCCESS"
            require(status == expected, "wrong Java tool result")
        ids = (work / "invocations").read_text().splitlines()
        require(ids == [call_id], "invocation count or tool ID mismatch")
        committed = not (cancelled and checkpoint == "before")
        for filename, expected in (("receipt", committed), ("cancel-observed", cancelled)):
            path = work / filename
            require(path.exists() == expected, f"wrong {filename} presence")
            if expected:
                require(path.read_text() == call_id + "\n", f"wrong {filename} identity")
        print(f"PASS {mode}-{checkpoint} client={status} invocations=1 receipt={int(committed)} "
              f"cancel_observed={int(cancelled)}", flush=True)


def run(executable):
    executable = shutil.which(executable)
    require(executable is not None, "Pi executable not found")
    executable = os.path.abspath(executable)
    subprocess.run(["bash", "build.sh"], cwd=ROOT, check=True)
    pi = [executable, "--mode", "rpc", "--offline", "--no-session", "--no-extensions", "--no-mcp",
          "--no-skills", "--no-prompt-templates", "--no-context-files", "--no-approve",
          "-e", str(ROOT / "tests/tool_fixture.ts"), "--provider", "fixture", "--model", "fixed",
          "--tools", "record_receipt"]
    with tempfile.TemporaryDirectory() as classes:
        cp = f"{ROOT}/target/classes:{ROOT}/target/lib/*"
        subprocess.run(["javac", "--release", "17", "-encoding", "UTF-8", "-cp", cp, "-d", classes,
                        str(ROOT / "tests/ToolChecks.java")], check=True)
        java = ["java", "-cp", classes + ":" + cp, "bridge.rpc.ToolChecks"]
        for mode, checkpoint in (("complete", "after"), ("cancel", "before"), ("cancel", "after"),
                                 ("disconnect", "before"), ("disconnect", "after"), ("disconnect", "terminal"),
                                 ("cancel-disconnect", "before"), ("cancel-disconnect", "after"), ("remote-cancel", "before")):
            test_case(pi, java, mode, checkpoint)


if __name__ == "__main__":
    if len(sys.argv) == 4 and sys.argv[1] == "--connect-test" and sys.argv[3] in ("abort", "observe"):
        connect_fixture(sys.argv[2], sys.argv[3] == "abort")
    elif len(sys.argv) == 2:
        run(sys.argv[1])
    else:
        raise SystemExit("usage: python3 tests/tool_checks.py <pi-executable>")
