#!/usr/bin/env python3
"""Verify stable promotion against a local TLS repository with disposable signing material."""
import hashlib
import os
from pathlib import Path
import runpy
import shutil
import subprocess
import sys

https = runpy.run_path(str(Path(__file__).with_name("apt_https.py")))
scripts = Path(__file__).resolve().parents[1] / "scripts/release"


def run(root):
    public = root / "public"
    public.mkdir()
    tls = root / "promotion-tls"
    old, new = (root / ("repo-" + version) for version in ("1.0.0", "1.1.0"))
    package = "archive-fixture"
    with https["serve"](public, tls) as origin:
        def check(candidate, version, checkpoint, failure=None):
            command = [sys.executable, str(scripts / "check-promotion.py"), origin, checkpoint,
                       str(candidate), package, version, "--ca-file", str(tls / "ca.crt")]
            proc = subprocess.run(command, text=True, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
            if failure is None and proc.returncode == 0:
                print(proc.stdout.strip())
            elif failure is not None and proc.returncode != 0 and failure in proc.stdout:
                print("PASS rejected: " + failure)
            else:
                raise RuntimeError(proc.stdout)

        def checkpoint():
            return hashlib.sha256((public / "dists/stable/InRelease").read_bytes()).hexdigest()

        def sign_older(snapshot, *, expired=False):
            dist = snapshot / "dists/stable"
            release = dist / "Release"
            lines = release.read_text().splitlines()
            dates = {"Date: ": "2 days ago"}
            if expired:
                dates["Valid-Until: "] = "1 day ago"
            for prefix, when in dates.items():
                stamp = subprocess.check_output(["date", "-u", "-R", "-d", when], text=True).strip()
                assert sum(line.startswith(prefix) for line in lines) == 1
                lines = [prefix + stamp if line.startswith(prefix) else line for line in lines]
            release.write_text("\n".join(lines) + "\n")
            subprocess.run(["gpg", "--batch", "--yes", "--local-user", os.environ["APT_SIGNING_FINGERPRINT"],
                            "--output", str(dist / "InRelease"), "--clearsign", str(release)], check=True)

        check(new, "1.1.0", "INITIAL")
        shutil.copytree(old, public, dirs_exist_ok=True)
        sign_older(public, expired=True)
        client = https["AptClient"](root / "expired-client", public / "publisher.gpg", origin,
                                    os.environ["APT_SIGNING_FINGERPRINT"])
        client.exec("apt-get", "-o", f"Acquire::https::CaInfo={tls / 'ca.crt'}", "update", failure=r"is expired")
        check(new, "1.1.0", checkpoint())
        check(new, "1.1.0", "INITIAL", "INITIAL requires an empty stable repository")
        check(new, "1.1.0", "0" * 64, "does not match the protected checkpoint")
        shutil.copytree(new, public, dirs_exist_ok=True)
        sign_older(public)
        check(old, "1.0.0", checkpoint(), "Candidate version must not decrease")
        check(new, "1.1.0", checkpoint())
        # Rebuild each architecture at the same version with a different payload.
        for arch in ("amd64", "arm64"):
            tree = root / ("root-1.1.0-" + arch)
            (tree / "usr/share" / package / "identity").write_text("revised fixture\n")
            revised = root / ("revised-" + arch + ".deb")
            subprocess.run(["dpkg-deb", "--build", "--root-owner-group", str(tree), str(revised)], check=True,
                           stdout=subprocess.DEVNULL)
            files = [str(revised if a == arch else root / ("1.1.0-" + a + ".deb")) for a in ("amd64", "arm64")]
            changed = root / ("changed-" + arch)
            subprocess.run(["bash", str(scripts / "make-apt-repo.sh"), *files, str(changed)], check=True,
                           stdout=subprocess.DEVNULL)
            check(changed, "1.1.0", checkpoint(), "Same version has different package bytes for " + arch)


if __name__ == "__main__":
    run(Path(sys.argv[1]).resolve())
