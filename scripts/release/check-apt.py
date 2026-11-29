#!/usr/bin/env python3
"""Read a signed two-architecture repository with an isolated, unprivileged APT client."""
import argparse
import contextlib
import functools
import hashlib
import http.server
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import threading


def run(args, *, env, cwd, failure=None):
    result = subprocess.run(args, env=env, cwd=cwd, text=True, stdout=subprocess.PIPE,
                            stderr=subprocess.STDOUT, check=False)
    if failure:
        if result.returncode == 0 or not re.search(failure, result.stdout, re.I):
            raise RuntimeError(f"Unexpected response from {args[0]}: {result.stdout}")
        diagnosis = re.search(failure, result.stdout, re.I).group()
        print(f"PASS {args[0]} rejected input: {diagnosis} (exit {result.returncode})")
    elif result.returncode != 0:
        raise RuntimeError(f"{args[0]} failed: {result.stdout}")
    return result.stdout


class LabHandler(http.server.SimpleHTTPRequestHandler):
    def log_message(self, fmt, *args):
        pass


@contextlib.contextmanager
def serve(directory):
    handler = functools.partial(LabHandler, directory=str(directory))
    with http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler) as server:
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            yield f"http://127.0.0.1:{server.server_port}"
        finally:
            server.shutdown()
            thread.join()


class AptClient:
    def __init__(self, root, key, url, fingerprint):
        self.root = root
        root.mkdir()
        for directory in ("lists/partial", "archives/partial", "parts", "gnupg"):
            (root / directory).mkdir(parents=True)
        (root / "gnupg").chmod(0o700)
        (root / "status").touch()
        shutil.copyfile(key, root / "trusted.gpg")
        (root / "test.sources").write_text(
            f"Types: deb\nURIs: {url}\nSuites: stable\nComponents: main\n"
            f"Architectures: amd64 arm64\nSigned-By: {root}/trusted.gpg\n")
        conf = root / "apt.conf"
        conf.write_text(f'''Dir::Etc::parts "{root}/parts";
Dir::Etc::main "/dev/null";
Dir::Etc::sourcelist "{root}/test.sources";
Dir::Etc::sourceparts "{root}/parts";
Dir::State "{root}";
Dir::State::status "{root}/status";
Dir::State::lists "{root}/lists";
Dir::Cache "{root}";
Dir::Cache::archives "{root}/archives";
Dir::Cache::pkgcache "";
Dir::Cache::srcpkgcache "";
Dir::Log "{root}";
APT::Architecture "amd64";
APT::Architectures {{ "amd64"; "arm64"; }};
Acquire::Languages "none";
Acquire::Retries "0";
Acquire::http::Proxy "DIRECT";
APT::Update::Error-Mode "any";
''')
        self.env = dict(os.environ, LC_ALL="C", APT_CONFIG=str(conf), GNUPGHOME=str(root / "gnupg"))
        listing = self.exec("gpg", "--batch", "--with-colons", "--show-keys", "trusted.gpg")
        primaries = re.findall(r"^pub:[^\n]*\nfpr:+([0-9A-F]+):", listing, re.M)
        if primaries != [fingerprint.upper()]:
            raise RuntimeError("Trust file must contain only the expected primary key")

    def exec(self, *args, failure=None):
        return run(args, cwd=self.root, env=self.env, failure=failure)

    def fetch(self, package, version):
        self.exec("apt-get", "update")
        for arch in ("amd64", "arm64"):
            qualified = f"{package}:{arch}"
            policy = self.exec("apt-cache", "policy", qualified)
            if f"Candidate: {version}\n" not in policy:
                raise RuntimeError(f"Unexpected candidate for {qualified}: {policy}")
            self.exec("apt-get", "download", f"{qualified}={version}")
            files = list(self.root.glob(f"*_{arch}.deb"))
            if len(files) != 1:
                raise RuntimeError("Expected one downloaded package for the requested architecture")
            deb = files[0]
            fields = [self.exec("dpkg-deb", "-f", str(deb), field).strip()
                      for field in ("Package", "Version", "Architecture")]
            if fields != [package, version, arch]:
                raise RuntimeError(f"Downloaded metadata mismatch: {fields}")
            digest = hashlib.sha256()
            with deb.open("rb") as stream:
                for block in iter(lambda: stream.read(1024 * 1024), b""):
                    digest.update(block)
            print(f"PASS {qualified} candidate={version} download SHA256={digest.hexdigest()}")
            deb.unlink()


def tamper_cases(root, args, url, repo):
    # The caller supplies a disposable copy of the repository for these cases.
    release = repo / "dists/stable/InRelease"
    original = release.read_bytes()
    if b"Suite: stable" not in original:
        raise RuntimeError("Expected a stable Release")
    release.write_bytes(original.replace(b"Suite: stable", b"Suite: staged", 1))
    invalid = AptClient(root / "bad-release", args.key, url, args.fingerprint)
    invalid.exec("apt-get", "update", failure=r"BADSIG|invalid signature|bad signature|bad OpenPGP")
    release.write_bytes(original)
    client = AptClient(root / "bad-payload", args.key, url, args.fingerprint)
    client.exec("apt-get", "update")
    (deb,) = (repo / "pool/main/amd64").glob("*.deb")
    with deb.open("r+b") as stream:
        stream.seek(-1, os.SEEK_END)
        byte = stream.read(1)
        stream.seek(-1, os.SEEK_END)
        stream.write(bytes([byte[0] ^ 1]))
    client.exec("apt-get", "download", f"{args.package}:amd64={args.version}",
                failure=r"Hash Sum mismatch")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("repo", type=Path)
    parser.add_argument("key", type=Path)
    parser.add_argument("fingerprint")
    parser.add_argument("package")
    parser.add_argument("version")
    parser.add_argument("--tamper", action="store_true", help="check tampering on a temporary copy")
    parser.add_argument("--previous-version", help="simulate an upgrade from this installed version")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="apt-read-") as tmp:
        root = Path(tmp)
        repo = args.repo.resolve()
        if args.tamper:
            repo = Path(shutil.copytree(repo, root / "tamper-copy"))
        with serve(repo) as url:
            client = AptClient(root / "positive", args.key, url, args.fingerprint)
            client.fetch(args.package, args.version)
            if args.previous_version:
                # Synthetic installed state permits an upgrade simulation without touching dpkg.
                for arch in ("amd64", "arm64"):
                    (client.root / "status").write_text(
                        f"Package: {args.package}\nStatus: install ok installed\nArchitecture: {arch}\n"
                        f"Version: {args.previous_version}\nDescription: test package\n\n")
                    plan = client.exec("apt-get", "-s", "--only-upgrade", "install", f"{args.package}:{arch}")
                    if not any(line.startswith("Inst ") and f"[{args.previous_version}]" in line
                               and f"({args.version} " in line for line in plan.splitlines()):
                        raise RuntimeError("Unexpected upgrade plan: " + plan)
                    print(f"PASS {arch} simulated upgrade {args.previous_version} -> {args.version}")
            if args.tamper:
                tamper_cases(root, args, url, repo)


if __name__ == "__main__":
    main()
