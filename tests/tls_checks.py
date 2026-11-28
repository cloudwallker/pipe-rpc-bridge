"""Exercise the relay's HTTPS hop with a temporary CA trust store and a real local device."""
from contextlib import ExitStack
from http.client import HTTPConnection
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import secrets
import ssl
import subprocess
import sys
import tempfile
import threading
from uuid import uuid4

from remote_checks import Server, http
from task_checks import Device, Task, request, setup_device


def run(work, pi):
    cert, key, store = (work / name for name in ("endpoint.crt", "endpoint.key", "trust.jks"))
    env = dict(os.environ, KEYSTORE_PASSWORD=secrets.token_urlsafe(32))
    subprocess.run(["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "1",
                    "-subj", "/CN=localhost", "-addext", "subjectAltName=DNS:localhost",
                    "-keyout", str(key), "-out", str(cert)], stderr=subprocess.DEVNULL, check=True)
    subprocess.run(["keytool", "-importcert", "-noprompt", "-alias", "test-endpoint", "-file", str(cert),
                    "-keystore", str(store), "-storetype", "JKS", "-storepass:env", "KEYSTORE_PASSWORD"],
                   env=env, stderr=subprocess.DEVNULL, check=True)
    owner_key, node_key = (secrets.token_urlsafe(32) for _ in range(2))
    relay_env = dict(os.environ, OWNER=owner_key, NODE=node_key)
    store_args = ["-Djavax.net.ssl.trustStore=" + str(store), "-Djavax.net.ssl.trustStoreType=JKS"]
    with ExitStack() as cleanup:
        node = setup_device(cleanup, "desk", node_key, work, pi, Server)
        received = []
        replace_identity = None

        class ReverseProxy(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def forward(self):
                auth = self.headers.get("Authorization", "")
                principal = self.headers.get("X-Pi-Principal")
                received.append((self.command, self.path, secrets.compare_digest(auth, "Bearer " + node_key), principal))
                headers = {"Authorization": auth}
                for name in ("Content-Type", "X-Pi-Principal"):
                    if name in self.headers:
                        headers[name] = self.headers[name]
                payload = self.rfile.read(int(self.headers.get("Content-Length", 0)))
                conn = HTTPConnection("127.0.0.1", node.port, timeout=5)
                try:
                    conn.request(self.command, self.path, body=payload, headers=headers)
                    upstream = conn.getresponse()
                    body = upstream.read()
                    if replace_identity and self.path.endswith("/result") and upstream.status == 200:
                        data = json.loads(body)
                        data[replace_identity] = "another-owner" if replace_identity == "owner" else str(uuid4())
                        body = json.dumps(data).encode()
                    self.send_response(upstream.status)
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                finally:
                    conn.close()

            do_GET = forward
            do_POST = forward
            do_PUT = forward

        proxy = ThreadingHTTPServer(("127.0.0.1", 0), ReverseProxy)
        cleanup.callback(proxy.server_close)
        tls = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        tls.load_cert_chain(cert, key)
        proxy.socket = tls.wrap_socket(proxy.socket, server_side=True)
        thread = threading.Thread(target=proxy.serve_forever, daemon=True)
        thread.start()
        cleanup.callback(thread.join, 3)
        cleanup.callback(proxy.shutdown)

        def relay(host, vm_args):
            cfg = {"accounts": [{"id": "owner", "credentialEnv": "OWNER"}],
                   "devices": [{"id": "desk", "owner": "owner", "credentialEnv": "NODE",
                                "baseUrl": f"https://{host}:{proxy.server_port}"}]}
            config_file = work / "registry.json"
            config_file.write_text(json.dumps(cfg))
            server = Server("AccountRelay", [str(config_file), "0"], work, relay_env, vm_args)
            cleanup.callback(server.close)
            return server.port

        path = "/v1/devices/desk/state"
        http(relay("localhost", ()), path, owner_key, 502)
        http(relay("127.0.0.1", store_args), path, owner_key, 502)
        assert received == []
        print("PASS untrusted certificate and wrong hostname rejected before HTTP")
        trusted = relay("localhost", store_args)
        state = http(trusted, path, owner_key, 200)[1]
        assert state["device"] == "desk" and state["isStreaming"] is False
        abort = "/v1/devices/desk/sessions/" + state["session"] + "/abort"
        assert http(trusted, abort, owner_key, 200, "POST")[1]["accepted"] is True
        assert received == [("GET", path, True, None), ("POST", abort, True, None)]
        print("PASS trusted HTTPS proxy to Pi, device-only credential and session-bound abort")

        device = Device("desk", work / "desk", owner_key, node_key, trusted, state["session"])
        task = Task(device, str(uuid4()), secrets.randbelow(1000), secrets.randbelow(1000))
        accepted = request(trusted, task.path, owner_key, 202, "PUT", {"prompt": task.prompt},
                           extra={"X-Pi-Principal": "forged-owner"})
        assert set(accepted) == {"device", "session", "task", "state"}
        assert accepted["task"] == task.task_id and accepted["session"] == device.epoch
        assert received[-1] == ("PUT", task.path, True, "owner")
        page = task.first_text_page()
        task.release()
        result = task.check_finished(page, "unrelated-job")
        assert set(result) == {"device", "session", "task", "state", "text"}
        assert result["text"] == task.answer and device.calls()[0]["input"] == task.prompt
        assert ("GET", task.path + "/events?after=" + str(page["next"]), True, "owner") in received
        assert all(valid and principal == "owner" for _, _, valid, principal in received[2:])
        print("PASS HTTPS task: bound owner, submitted prompt, live progress, resumed cursor and exact Pi result")

        for replace_identity in ("owner", "task"):
            rejected = task.call("/result", code=502)
            assert set(rejected) == {"error"} and task.tag not in rejected["error"]
        replace_identity = None
        assert task.call("/result")["text"] == task.answer
        print("PASS HTTPS relay rejects mismatched owner and task responses, then returns the original result")


if __name__ == "__main__":
    if len(sys.argv) != 2:
        raise SystemExit("usage: python3 tests/tls_checks.py <pi-executable>")
    with tempfile.TemporaryDirectory(prefix="rpc-tls-") as folder:
        run(Path(folder), str(Path(sys.argv[1]).absolute()))
