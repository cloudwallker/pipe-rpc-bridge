#!/usr/bin/env python3
"""Compare accepted DEBs against the authenticated stable repository before promotion."""
import argparse
from email.parser import Parser
from email.utils import parsedate_to_datetime
import hashlib
import os
from pathlib import Path
import re
import runpy
import subprocess
import tempfile
from urllib.parse import urlsplit

AptClient = runpy.run_path(str(Path(__file__).with_name("check-apt.py")))["AptClient"]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("origin", help="canonical HTTPS base URL of the stable repository")
    parser.add_argument("checkpoint", help="published InRelease SHA-256, or INITIAL for first publication")
    parser.add_argument("snapshot", type=Path)
    parser.add_argument("package")
    parser.add_argument("version")
    parser.add_argument("--ca-file", type=Path)
    args = parser.parse_args()
    parsed = urlsplit(args.origin)
    if (parsed.scheme != "https" or not parsed.hostname or parsed.username is not None
            or parsed.query or parsed.fragment or any(c.isspace() for c in args.origin)):
        parser.error("published repository must use a credential-free HTTPS URL")
    origin = args.origin.rstrip("/")
    ca = args.ca_file.resolve() if args.ca_file else None
    if args.checkpoint == "INITIAL":
        for name in ("InRelease", "Release"):
            url = origin + "/dists/stable/" + name
            command = ["curl", "--proto", "=https", "--silent", "--show-error", "--max-time", "20",
                       "--output", "/dev/null", "--write-out", "%{http_code}"]
            if ca:
                command += ["--cacert", str(ca)]
            status = subprocess.check_output([*command, url], text=True)
            if status != "404":
                raise SystemExit(f"INITIAL requires an empty stable repository ({name}: HTTP {status})")
        print("PASS initial publication: no stable Release exists at the configured HTTPS origin")
        return
    if not re.fullmatch(r"[a-fA-F0-9]{64}", args.checkpoint):
        parser.error("supply the protected digest of the published InRelease")
    key = (args.snapshot / "publisher.gpg").resolve()
    fingerprint = os.environ["APT_SIGNING_FINGERPRINT"]
    with tempfile.TemporaryDirectory(prefix="apt-published-") as area:
        client = AptClient(Path(area) / "client", key, origin, fingerprint)
        # The protected digest identifies historical metadata even when renewing an expired index.
        options = ["-o", "Acquire::Check-Valid-Until=false", "-o", "Acquire::https::AllowRedirect=false",
                   "-o", "Acquire::https::Timeout=20"]
        if ca:
            options += ["-o", f"Acquire::https::CaInfo={ca}"]
        client.exec("apt-get", *options, "update")
        (published,) = (client.root / "lists").glob("*_InRelease")
        if hashlib.sha256(published.read_bytes()).hexdigest() != args.checkpoint.lower():
            raise SystemExit("Published InRelease does not match the protected checkpoint")
        versions = set()
        for arch in ("amd64", "arm64"):
            metadata = client.exec("apt-cache", "--no-all-versions", "show", f"{args.package}:{arch}")
            record = Parser().parsestr(metadata)
            if record["Package"] != args.package or record["Architecture"] != arch:
                raise SystemExit(f"Missing published package for {arch}")
            previous = record["Version"]
            versions.add(previous)
            if subprocess.run(["dpkg", "--compare-versions", args.version, "gt", previous]).returncode == 0:
                continue
            if args.version != previous:
                raise SystemExit(f"Candidate version must not decrease ({previous} -> {args.version})")
            (deb,) = (args.snapshot / "pool/main" / arch).glob("*.deb")
            with deb.open("rb") as source:
                digest = hashlib.file_digest(source, "sha256").hexdigest()
            if digest != record["SHA256"]:
                raise SystemExit(f"Same version has different package bytes for {arch}")
        if len(versions) != 1:
            raise SystemExit("Published architectures have different versions")
        # The source emits a clear-signed RFC822 Release; use its authenticated Date.
        previous_date = re.search(rb"^Date: (.+)$", published.read_bytes(), re.M)
        candidate = Parser().parsestr((args.snapshot / "dists/stable/Release").read_text())
        if not previous_date or parsedate_to_datetime(candidate["Date"]) <= parsedate_to_datetime(previous_date[1].decode()):
            raise SystemExit("Candidate Release date must be later than the published Release")
        print(f"PASS stable publication: {versions.pop()} -> {args.version}, both architectures checked")


if __name__ == "__main__":
    main()
