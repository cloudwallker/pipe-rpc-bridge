"""Exercise the service launcher against a JVM, its RPC child and a new-session leaf."""

import json
import os
import re
import shutil
import signal
import subprocess
import tempfile
import time
from contextlib import contextmanager
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
CGROUPS = Path("/sys/fs/cgroup")


def until(predicate, description, seconds=8):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        value = predicate()
        if value:
            return value
        time.sleep(0.025)
    raise AssertionError("Timed out waiting for " + description)


def identity(pid):
    try:
        stat = Path(f"/proc/{pid}/stat").read_text()
    except (FileNotFoundError, ProcessLookupError):
        return None
    # Fields 3 and 22 after the closing parenthesis of the command name.
    fields = stat.rsplit(") ", 1)[1].split()
    return fields[19], fields[0]


def unit_info(unit):
    output = subprocess.check_output(
        ["systemctl", "--user", "show", unit, "-p", "MainPID", "-p", "ControlGroup"],
        text=True, timeout=4,
    )
    properties = dict(line.split("=", 1) for line in output.splitlines())
    group = properties["ControlGroup"]
    assert group.startswith("/") and group.endswith("/" + unit), group
    return int(properties["MainPID"]), CGROUPS / group[1:]


def assert_drained(cgroup, starts):
    def empty():
        try:
            return "populated 0" in (cgroup / "cgroup.events").read_text().splitlines()
        except FileNotFoundError:
            return True

    def gone():
        for pid, start in starts.items():
            current = identity(pid)
            if current and current[0] == start:
                return False
        return True

    until(empty, "the service cgroup to empty")
    until(gone, "all original PIDs, including zombies, to disappear")


class Session:
    def __init__(self, directory, runner, unit, pids):
        self.directory = directory
        self.runner = runner
        self.unit = unit
        self.pids = pids
        main_pid, self.cgroup = unit_info(unit)
        assert main_pid == pids["jvm"]
        group = "/" + str(self.cgroup.relative_to(CGROUPS))
        self.starts = {}
        for name, pid in self.pids.items():
            assert f"0::{group}" in Path(f"/proc/{pid}/cgroup").read_text().splitlines()
            start, state = identity(pid)
            assert state != "Z", (name, pid)
            self.starts[pid] = start
        leaf = pids["leaf"]
        assert os.getsid(leaf) == leaf
        mask = re.search(r"^SigIgn:\s+([0-9a-fA-F]+)", Path(f"/proc/{leaf}/status").read_text(), re.M)
        assert mask and int(mask.group(1), 16) & (1 << (signal.SIGTERM - 1))

    def assert_alive(self):
        assert self.runner.poll() is None, self.unit
        for name, pid in self.pids.items():
            current = identity(pid)
            assert current and current[0] == self.starts[pid] and current[1] != "Z", (name, pid)

    def signal_jvm(self, sig):
        pid = self.pids["jvm"]
        fd = os.pidfd_open(pid)
        try:
            self.assert_alive()
            signal.pidfd_send_signal(fd, sig)
        finally:
            os.close(fd)

    def release(self):
        (self.directory / "continue").touch()

    def assert_reclaimed(self, normal=False, cooperative=False):
        status = self.runner.wait(timeout=8)
        if normal:
            log = (self.directory / "run.log").read_text()
            assert "child exit=0" in log, (status, log)
            if cooperative:
                assert status == 0, (status, log)
            elif status != 0:
                # The main job succeeded; systemd also reports a failed stop if
                # the surviving leaf required SIGKILL at the stop timeout.
                journal = subprocess.check_output([
                    "journalctl", "--user", "-u", self.unit, "--output=json",
                    "--output-fields=UNIT_RESULT", "--no-pager",
                ], text=True, timeout=4)
                assert any(json.loads(line).get("UNIT_RESULT") == "timeout"
                           for line in journal.splitlines()), (status, journal)
        assert_drained(self.cgroup, self.starts)


@contextmanager
def launch_unit(directory, args, env=None):
    log = directory / "run.log"
    unit = None
    with log.open("w") as output:
        runner = subprocess.Popen(["bash", "scripts/run-session.sh", *args], env=env,
                                  cwd=ROOT, stdin=subprocess.DEVNULL,
                                  stdout=output, stderr=subprocess.STDOUT)
        try:
            match = until(lambda: re.search(r"^session unit=(pi-rpc-[a-f0-9-]{36}\.service)$",
                                            log.read_text(), re.M), "service name")
            unit = match.group(1)
            yield runner, unit, log
        finally:
            if unit and runner.poll() is None:
                subprocess.run(["systemctl", "--user", "stop", unit], check=False,
                               stdout=subprocess.DEVNULL, timeout=8)
            runner.wait(timeout=8)


@contextmanager
def start(directory, cooperative=False):
    directory.mkdir()
    if cooperative:
        (directory / "cooperative").touch()
    executable = directory / "rpc-fixture"
    shutil.copyfile(ROOT / "tests/tree_worker.py", executable)
    executable.chmod(0o700)
    with launch_unit(directory, ["--pi", str(executable)]) as (runner, unit, log):
        def ready():
            if runner.poll() is not None:
                raise AssertionError(log.read_text())
            return (directory / "leaf-ready").exists() and (directory / "pids.json").exists()

        until(ready, "RPC child and detached leaf to start")
        yield Session(directory, runner, unit, json.loads((directory / "pids.json").read_text()))


def main():
    if not (CGROUPS / "cgroup.controllers").is_file():
        raise SystemExit("cgroup v2 required")
    for mode, sig in (("normal", None), ("SIGTERM", signal.SIGTERM), ("SIGKILL", signal.SIGKILL)):
        with tempfile.TemporaryDirectory(prefix="pipe-tree-") as tmp:
            root = Path(tmp)
            with start(root / "control", cooperative=True) as control, start(root / "target") as target:
                assert target.cgroup != control.cgroup
                if sig:
                    target.signal_jvm(sig)
                else:
                    target.release()
                target.assert_reclaimed(normal=not sig)
                control.assert_alive()
                control.release()
                control.assert_reclaimed(normal=True, cooperative=True)
            print(f"PASS {mode}: JVM, RPC child and detached leaf gone; peer session completed", flush=True)


if __name__ == "__main__":
    main()
