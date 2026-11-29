"""Check concurrent builds on Linux. Run bash build.sh first to seed the verified JAR cache."""
import hashlib
import os
from pathlib import Path
import shutil
import signal
import subprocess
import tempfile
import time

ROOT = Path(__file__).resolve().parents[1]
CLASSPATH = "target/classes:target/lib/*"
PROBE = ["java", "-cp", CLASSPATH, "bridge.rpc.BuildProbe"]
READY = "bridge.rpc.DeviceEndpoint / com.fasterxml.jackson.databind.ObjectMapper"

PROBE_SOURCE = """package bridge.rpc;
import java.nio.file.Files;
import java.nio.file.Path;
public class BuildProbe {
    public static void main(String[] args) throws Exception {
        if (args.length == 1) {
            Files.createFile(Path.of(args[0]));
            System.in.read();
        }
        System.out.println(Class.forName("bridge.rpc.DeviceEndpoint").getName() + " / " +
                           Class.forName("com.fasterxml.jackson.databind.ObjectMapper").getName());
    }
}
"""

# Hold two real builds at the same point. The fetch shim copies the original
# pinned bytes from the cache; the compiler shim delegates to the real javac.
FETCH = r'''#!/usr/bin/env bash
set -euo pipefail
while [[ $1 != https://* ]]; do shift; done
src="$CACHE/${1##*/}"
test "$2" = -o
partial=$3
if [[ $MODE == cold && $src == */jackson-databind-* ]]; then
    head -c 4 "$src" > "$partial"
    printf '%s\n' "$partial" > "$BUILD_ID.ready"
    while [[ ! -f release ]]; do sleep 0.025; done
fi
cp -- "$src" "$partial"
'''
COMPILE = r'''#!/usr/bin/env bash
set -euo pipefail
args=("$@")
while [[ $1 != -d ]]; do shift; done
output=$2
if [[ $MODE == warm || $MODE == failure ]]; then
    mkdir -p "$output/bridge/rpc"
    printf '\312\376' > "$output/bridge/rpc/DeviceEndpoint.class"
    if [[ $MODE == warm ]]; then
        printf '%s\n' "$output" > "$BUILD_ID.ready"
        while [[ ! -f release ]]; do sleep 0.025; done
    fi
fi
exec "$REAL_JAVAC" "${args[@]}"
'''


def wait_for(paths, processes):
    until = time.monotonic() + 30
    while not all(path.is_file() and path.stat().st_size for path in paths):
        if any(proc.poll() is not None for proc in processes):
            raise RuntimeError("build exited before reaching its checkpoint")
        if time.monotonic() >= until:
            raise TimeoutError("build checkpoint deadline")
        time.sleep(.025)


def pair(work, env, mode, check=None):
    gate = work / "release"
    markers = [work / f"{idx}.ready" for idx in (1, 2)]
    for path in [gate, *markers]:
        path.unlink(missing_ok=True)
    builds = []
    try:
        try:
            for idx in (1, 2):
                builds.append(subprocess.Popen(
                    ["bash", "build.sh"], cwd=work, env=dict(env, MODE=mode, BUILD_ID=str(idx)),
                    start_new_session=True))
            wait_for(markers, builds)
            if check:
                check()
            if markers[0].read_text() == markers[1].read_text():
                raise AssertionError(f"{mode}: concurrent builds share an incomplete output")
        finally:
            gate.touch()
        deadline = time.monotonic() + 55
        for proc in builds:
            if proc.wait(timeout=max(0, deadline - time.monotonic())) != 0:
                raise RuntimeError(f"{mode}: build failed")
    except BaseException:
        # Each build's compiler, fetch process and gate waiter inherit its process group.
        for proc in builds:
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
        survivors = []
        for proc in builds:
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                survivors.append(proc.pid)
        if survivors:
            raise RuntimeError(f"build cleanup timed out for PIDs {survivors}")
        raise


def verify(work):
    cache = ROOT / "target/lib"
    if not cache.is_dir():
        raise SystemExit("Run bash build.sh first to populate target/lib")
    shutil.copytree(ROOT / "src", work / "src")
    shutil.copyfile(ROOT / "build.sh", work / "build.sh")
    package = work / "src/main/java/bridge/rpc"
    (package / "BuildProbe.java").write_text(PROBE_SOURCE)
    bin_dir = work / "bin"
    bin_dir.mkdir()
    for name, source in [("curl", FETCH), ("javac", COMPILE)]:
        tool = bin_dir / name
        tool.write_text(source)
        tool.chmod(0o700)
    env = dict(os.environ, CACHE=str(cache), REAL_JAVAC=shutil.which("javac"),
               PATH=str(bin_dir) + os.pathsep + os.environ["PATH"])
    classes = work / "target/classes"
    classes.mkdir(parents=True)
    sentinel = classes / "local-marker"
    sentinel.write_text("keep")
    pair(work, env, "cold")
    print("PASS concurrent cold builds use separate downloads and publish verified JARs", flush=True)

    def probe():
        assert subprocess.check_output(PROBE, cwd=work, text=True, timeout=10).strip() == READY

    probe()
    with subprocess.Popen([*PROBE, "jvm.ready"], cwd=work, stdin=subprocess.PIPE,
                          stdout=subprocess.PIPE, text=True) as live:
        try:
            deadline = time.monotonic() + 10
            while not (work / "jvm.ready").exists():
                if live.poll() is not None or time.monotonic() >= deadline:
                    raise RuntimeError("waiting JVM failed to start")
                time.sleep(.025)

            def during_compile():
                probe()
                answer, _ = live.communicate("\n", timeout=10)
                assert live.returncode == 0 and answer.strip() == READY

            pair(work, env, "warm", during_compile)
        finally:
            if live.poll() is None:
                live.kill()
    probe()
    print("PASS running and new JVMs load complete classes during overlapping recompiles", flush=True)

    def fingerprints():
        return {p.relative_to(classes): hashlib.sha256(p.read_bytes()).digest() for p in classes.rglob("*.class")}

    before = fingerprints()
    (package / "Broken.java").write_text("package bridge.rpc; class Broken {")
    failed = subprocess.run(["bash", "build.sh"], env=dict(env, MODE="failure"), cwd=work,
                            capture_output=True, timeout=45)
    assert failed.returncode != 0 and b"Broken.java" in failed.stderr
    assert fingerprints() == before and sentinel.read_text() == "keep"
    assert not list((work / "target").glob(".build.*"))
    probe()
    print("PASS a failed javac leaves previous class bytes runnable and preserves unrelated files", flush=True)


if __name__ == "__main__":
    with tempfile.TemporaryDirectory(prefix="rpc-build-") as directory:
        verify(Path(directory))
