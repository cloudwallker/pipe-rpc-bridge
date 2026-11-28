"""Run two supervised DeviceEndpoint JVMs against a supplied Linux Pi executable."""

import os
import re
import secrets
import signal
import sys
import tempfile
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

from remote_checks import http
from tree_checks import assert_drained, identity, launch_unit, unit_info, until


@dataclass
class Device:
    port: int
    name: str
    main_pid: int
    cgroup: Path
    starts: dict
    epoch: str

    def state(self, token, status=200):
        return http(self.port, f"/v1/devices/{self.name}/state", token, status)[1]

    def assert_alive(self):
        for pid, start in self.starts.items():
            current = identity(pid)
            assert current and current[0] == start and current[1] != "Z", pid


@contextmanager
def start(directory, executable, token):
    config = directory / "config"
    config.mkdir(parents=True)
    env = dict(os.environ, PI_DEVICE_CREDENTIAL=token, PI_CODING_AGENT_DIR=str(config))
    args = ["--device", directory.name, "0", str(executable)]
    with launch_unit(directory, args, env) as (runner, unit, log):
        def listening():
            if runner.poll() is not None:
                raise AssertionError("Device endpoint exited before it opened its port")
            return re.search(r"^listening=(\d+)$", log.read_text(), re.M)

        port = int(until(listening, "device endpoint to listen", seconds=15).group(1))
        main_pid, cgroup = unit_info(unit)
        device = Device(port, directory.name, main_pid, cgroup, {}, "")
        state = device.state(token)
        assert state["device"] == device.name and state["isStreaming"] is False
        device.epoch = state["session"]
        for raw in (cgroup / "cgroup.procs").read_text().split():
            pid = int(raw)
            stamp = identity(pid)
            assert stamp and stamp[1] != "Z", pid
            device.starts[pid] = stamp[0]
            proc = Path(f"/proc/{pid}")
            assert token.encode() not in (proc / "cmdline").read_bytes()
            if pid != main_pid:
                env_entries = (proc / "environ").read_bytes().split(b"\0")
                assert not any(item.startswith(b"PI_DEVICE_CREDENTIAL=") for item in env_entries)
        assert main_pid in device.starts and len(device.starts) >= 2
        yield device
    assert token not in log.read_text()


def run(executable):
    target_token, peer_token = (secrets.token_urlsafe(32) for _ in range(2))
    with tempfile.TemporaryDirectory(prefix="pipe-devices-") as tmp:
        root = Path(tmp)
        with start(root / "target", executable, target_token) as target, \
                start(root / "peer", executable, peer_token) as peer:
            assert target.cgroup != peer.cgroup and target.epoch != peer.epoch
            target.state(peer_token, 401)
            peer.state(target_token, 401)
            fd = os.pidfd_open(target.main_pid)
            try:
                target.assert_alive()
                signal.pidfd_send_signal(fd, signal.SIGKILL)
            finally:
                os.close(fd)
            assert_drained(target.cgroup, target.starts)
            peer.assert_alive()
            state = peer.state(peer_token)
            assert state == {"device": peer.name, "isStreaming": False, "session": peer.epoch}
    print("PASS supervised devices: target JVM and Pi reclaimed; peer answered in its original session")
    print("PASS device credentials: rejected by peer, absent from Pi child environment and service command lines")


if __name__ == "__main__":
    if len(sys.argv) != 2:
        raise SystemExit("usage: python3 tests/supervised_devices.py /absolute/path/to/pi")
    run(Path(sys.argv[1]).absolute())
