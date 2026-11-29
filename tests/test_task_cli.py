"""Exercise the Python control client through a loopback relay."""
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, HTTPServer
import json
import os
from pathlib import Path
import secrets
import socket
import subprocess
import sys
import threading
import unittest
from uuid import UUID, uuid4


CLI = Path(__file__).resolve().parents[1] / "scripts" / "pi-task.py"


@contextmanager
def relay(answer):
    key = secrets.token_urlsafe(32)
    calls = []

    class Handler(BaseHTTPRequestHandler):
        def reply(self):
            if self.headers.get("Authorization") != "Bearer " + key:
                self.send_error(401)
                return
            length = int(self.headers.get("Content-Length", 0))
            body = json.loads(self.rfile.read(length)) if length else None
            calls.append((self.command, self.path, body))
            response = answer(*calls[-1])
            if response is None:
                self.send_response(202)
                self.send_header("Content-Length", "50")
                self.end_headers()
                self.wfile.write(b"{")
                self.connection.shutdown(socket.SHUT_RDWR)
                return
            status, data = response
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(json.dumps(data, ensure_ascii=False).encode("utf-8"))

        do_GET = do_PUT = do_POST = reply

        def log_message(self, *args):
            pass

    with HTTPServer(("127.0.0.1", 0), Handler) as server, socket.socket() as unavailable_proxy:
        # Reserve a port without listening so the fixture never relies on a user's proxy settings.
        unavailable_proxy.bind(("127.0.0.1", 0))
        proxy = f"http://127.0.0.1:{unavailable_proxy.getsockname()[1]}"
        env = {k: v for k, v in os.environ.items() if k.lower() not in ("http_proxy", "no_proxy")}
        env.update(PI_ACCOUNT_CREDENTIAL=key, http_proxy=proxy, no_proxy="", PYTHONIOENCODING="ascii")
        thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": .025})
        thread.start()
        try:
            def cli(*args, prompt=""):
                return subprocess.run(
                    [sys.executable, str(CLI), "--relay", f"http://127.0.0.1:{server.server_port}", *args],
                    input=prompt.encode("utf-8"), capture_output=True, timeout=8, env=env)
            yield cli, calls
        finally:
            server.shutdown()
            thread.join()


class ClientChecks(unittest.TestCase):
    def setUp(self):
        self.session, self.task = str(uuid4()), str(uuid4())
        self.ref = {"device": "desk", "session": self.session, "task": self.task}
        self.path = f"/v1/devices/desk/sessions/{self.session}/tasks/{self.task}"

    def test_devices_needs_no_device_id(self):
        with relay(lambda *args: (200, ["desk", "office-2"])) as (cli, calls):
            result = cli("devices")
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(json.loads(result.stdout), ["desk", "office-2"])
            self.assertEqual(calls, [("GET", "/v1/devices", None)])
        with relay(lambda *args: (200, ["invalid/name"])) as (cli, _):
            result = cli("devices")
            self.assertEqual((result.returncode, result.stdout), (1, b""))

    def test_submit_prints_one_json_response_without_watching(self):
        def answer(method, path, body):
            if path == "/v1/devices/desk/state":
                return 200, {"device": "desk", "session": self.session}
            return 202, dict(self.ref, task=path.rsplit("/", 1)[-1], state="queued")

        with relay(answer) as (cli, calls):
            prompt = "校对这段话 🐾\r\n保留换行\n最后一行\r"
            response = cli("--device", "desk", "submit", prompt=prompt)
            self.assertEqual(response.returncode, 0, response.stderr)
            self.assertEqual(len(response.stdout.splitlines()), 1)
            ref = json.loads(response.stdout)
            self.assertEqual(ref, dict(self.ref, task=str(UUID(ref["task"])), state="queued"))
            path = self.path.rsplit("/", 1)[0] + "/" + ref["task"]
            self.assertEqual(calls, [("GET", "/v1/devices/desk/state", None), ("PUT", path, {"prompt": prompt})])
            self.assertEqual(response.stderr.decode().strip(), f"device=desk session={self.session} task={ref['task']}")

    def test_retry_after_lost_ack_reuses_the_original_handle_and_body(self):
        recorded = []
        def answer(method, path, body):
            recorded.append((method, path, body))
            if len(recorded) == 1:
                return None
            return 202, dict(self.ref, state="running")

        with relay(answer) as (cli, _):
            args = ("--device", "desk", "submit", "--session", self.session, "--task", self.task)
            lost = cli(*args, prompt="同一正文")
            self.assertEqual((lost.returncode, lost.stdout), (1, b""))
            self.assertIn(f"task={self.task}".encode(), lost.stderr)
            self.assertNotIn(b"Traceback", lost.stderr)
            ack = cli(*args, prompt="同一正文")
            self.assertEqual(ack.returncode, 0, ack.stderr)
            self.assertEqual(json.loads(ack.stdout), dict(self.ref, state="running"))
            self.assertEqual(recorded, [("PUT", self.path, {"prompt": "同一正文"})] * 2)

    def test_result_reads_once_in_any_state(self):
        cases = [{"state": "running"}, {"state": "succeeded", "text": "完成 🌏"},
                 {"state": "unknown", "error": "task_timeout"}]
        for fields in cases:
            with self.subTest(state=fields["state"]), relay(lambda *args: (200, dict(self.ref, **fields))) as (cli, calls):
                result = cli("--device", "desk", "result", self.session, self.task)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(json.loads(result.stdout.decode("utf-8")), dict(self.ref, **fields))
                self.assertEqual(calls, [("GET", self.path + "/result", None)])

    def test_invalid_handoff_or_mismatched_response(self):
        with relay(lambda *args: (200, dict(self.ref, device="other", state="running"))) as (cli, calls):
            for args in (("result", self.session, self.task), ("--device", "desk", "submit", "--task", self.task),
                         ("--device", "desk", "watch", self.session, self.task, "--after", "-1")):
                with self.subTest(args=args):
                    result = cli(*args)
                    self.assertEqual((result.returncode, result.stdout), (2, b""))
            self.assertEqual(calls, [])
            result = cli("--device", "desk", "result", self.session, self.task)
            self.assertEqual((result.returncode, result.stdout), (1, b""))
            self.assertNotIn(b"other", result.stderr)
        with relay(lambda *args: (404, {"error": "private diagnostic"})) as (cli, _):
            result = cli("--device", "desk", "result", self.session, self.task)
            self.assertEqual((result.returncode, result.stdout), (1, b""))
            self.assertIn(b"HTTP 404", result.stderr)
            self.assertNotIn(b"private diagnostic", result.stderr)


if __name__ == "__main__":
    unittest.main()
