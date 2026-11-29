#!/usr/bin/env python3
"""Serve and verify a signed package snapshot over HTTPS on the Linux loopback interface."""
import argparse
from contextlib import contextmanager
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
import os
from pathlib import Path
import re
import runpy
import ssl
import subprocess
import tempfile
from threading import Thread
from urllib.parse import urlsplit

# Use the same isolated APT state, fingerprint check and DEB assertions as the HTTP tests.
AptClient = runpy.run_path(str(Path(__file__).resolve().parents[1] /
                               "scripts/release/check-apt.py"))["AptClient"]


def openssl(directory, *args):
    subprocess.run(["openssl", *args], cwd=directory, check=True,
                   stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)


def make_ca(directory, subject):
    openssl(directory, "req", "-new", "-x509", "-nodes", "-newkey", "rsa:2048",
            "-sha256", "-days", "1", "-subj", "/CN=" + subject,
            "-addext", "basicConstraints=critical,CA:TRUE",
            "-addext", "keyUsage=critical,keyCertSign,cRLSign",
            "-keyout", "ca.key", "-out", "ca.crt")


def make_tls_context(state):
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.minimum_version = ssl.TLSVersion.TLSv1_2
    with tempfile.TemporaryDirectory(dir=state) as tmp:
        work = Path(tmp)
        make_ca(work, "Loopback Test CA")
        openssl(work, "req", "-new", "-nodes", "-newkey", "rsa:2048",
                "-keyout", "server.key", "-out", "server.csr", "-subj", "/CN=loopback.invalid")
        (work / "extensions").write_text("basicConstraints=critical,CA:FALSE\n"
                                         "keyUsage=critical,digitalSignature,keyEncipherment\n"
                                         "extendedKeyUsage=serverAuth\nsubjectAltName=IP:127.0.0.1\n")
        openssl(work, "x509", "-req", "-in", "server.csr", "-CA", "ca.crt",
                "-CAkey", "ca.key", "-set_serial", "1", "-days", "1", "-sha256",
                "-extfile", "extensions", "-out", "server.crt")
        context.load_cert_chain(work / "server.crt", work / "server.key")
        (state / "ca.crt").write_bytes((work / "ca.crt").read_bytes())
    return context


class SnapshotHandler(SimpleHTTPRequestHandler):
    def log_message(self, fmt, *args):
        pass

    def send_head(self):
        target = Path(self.translate_path(self.path)).resolve()
        if not target.is_relative_to(Path(self.directory)) or not target.is_file():
            self.send_error(404)
            return None
        # A test may switch the live snapshot to another revision within the same second.
        del self.headers["If-Modified-Since"]
        return super().send_head()


@contextmanager
def serve(public, state):
    public, state = public.resolve(), state.resolve()
    if not public.is_dir() or state.is_relative_to(public):
        raise ValueError("Provide a snapshot directory and a separate empty state directory")
    state.mkdir(mode=0o700, exist_ok=True)
    if any(state.iterdir()):
        raise ValueError("The state directory must be empty")
    tls = make_tls_context(state)
    handler = partial(SnapshotHandler, directory=str(public))
    with ThreadingHTTPServer(("127.0.0.1", 0), handler) as server:
        server.socket = tls.wrap_socket(server.socket, server_side=True)
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        url = f"https://127.0.0.1:{server.server_port}"
        try:
            (state / "url.tmp").write_text(url + "\n")
            (state / "url.tmp").replace(state / "url")
            yield url
        finally:
            server.shutdown()
            thread.join()


def apt_client(directory, public_key, fingerprint, url, ca):
    client = AptClient(directory, public_key, url, fingerprint)
    with (directory / "apt.conf").open("a") as config:
        host = urlsplit(url).hostname
        config.write(f'Acquire::https::{host}::CAInfo "{ca}";\n'
                     'Acquire::https::Verify-Peer "true";\n'
                     'Acquire::https::Verify-Host "true";\n'
                     'Acquire::https::Proxy "DIRECT";\n')
    return client


def unrelated_archive_key(root):
    home = root / "other-keyring"
    home.mkdir(mode=0o700)
    env = dict(os.environ, GNUPGHOME=str(home))
    gpg = ["gpg", "--batch"]
    try:
        subprocess.run(gpg + ["--pinentry-mode", "loopback", "--passphrase", "",
                              "--quick-generate-key", "Unrelated archive test key", "ed25519",
                              "sign", "1d"], env=env, check=True, stderr=subprocess.PIPE)
        keys = subprocess.check_output(gpg + ["--with-colons", "--list-keys"], env=env,
                                       stderr=subprocess.PIPE, text=True)
        fingerprint = next(row.split(":")[9] for row in keys.splitlines() if row.startswith("fpr:"))
        key = root / "unrelated.gpg"
        key.write_bytes(subprocess.check_output(gpg + ["--export", fingerprint], env=env))
        return key, fingerprint
    finally:
        subprocess.run(["gpgconf", "--homedir", str(home), "--kill", "gpg-agent"], check=True)


def rejected(client, name, expected):
    result = subprocess.run(["apt-get", "update"], cwd=client.root, env=client.env, text=True,
                            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=45)
    error = re.search(expected, result.stdout, re.I)
    if result.returncode != 100 or not error:
        raise RuntimeError(f"{name}: unexpected apt-get result {result.returncode}\n{result.stdout}")
    print(f"PASS {name}: {error.group()} (exit 100)")


def verify(args):
    with tempfile.TemporaryDirectory(prefix="apt-https-") as directory:
        root = Path(directory)
        state = root / "tls"
        with serve(args.repo, state) as url:
            ca = state / "ca.crt"
            good = apt_client(root / "positive", args.key, args.fingerprint, url, ca)
            good.fetch(args.package, args.version)

            other_ca = root / "other-ca"
            other_ca.mkdir(mode=0o700)
            make_ca(other_ca, "Unrelated Test CA")
            bad_ca = apt_client(root / "bad-ca", args.key, args.fingerprint, url, other_ca / "ca.crt")
            rejected(bad_ca, "wrong TLS CA", r"issuer is unknown|unable to get local issuer|unknown CA")

            bad_url = url.replace("127.0.0.1", "localhost")
            bad_name = apt_client(root / "bad-name", args.key, args.fingerprint, bad_url, ca)
            rejected(bad_name, "wrong TLS hostname", r"name in the certificate does not match|hostname mismatch")

            key, fingerprint = unrelated_archive_key(root)
            bad_key = apt_client(root / "bad-key", key, fingerprint, url, ca)
            rejected(bad_key, "wrong APT signing key", r"NO_PUBKEY|missing key|no public key")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    server = sub.add_parser("serve", help="write ca.crt and the ready URL to a separate empty directory")
    server.add_argument("public", type=Path)
    server.add_argument("state", type=Path)
    checker = sub.add_parser("verify", help="download both packages and run three independent trust failures")
    checker.add_argument("repo", type=Path)
    checker.add_argument("key", type=Path)
    checker.add_argument("fingerprint")
    checker.add_argument("package")
    checker.add_argument("version")
    args = parser.parse_args()
    if args.command == "verify":
        verify(args)
    else:
        from threading import Event
        with serve(args.public, args.state) as url:
            print(url, flush=True)
            Event().wait()


if __name__ == "__main__":
    main()
