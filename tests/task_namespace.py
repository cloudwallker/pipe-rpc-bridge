"""Run a device and its Pi workers in their own unprivileged Linux network namespace."""
from contextlib import closing
import os
from pathlib import Path
import select
import socket
import subprocess
import sys
import threading

from remote_checks import Server


class IsolatedDeviceServer:
    def __init__(self, name, args, cwd, env):
        device, port, executable = args
        if name != "DeviceEndpoint":
            raise ValueError("expected a device")
        # The tunnel's listening socket belongs to the relay's network namespace.
        with closing(socket.socket()) as listener:
            listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            listener.bind(("127.0.0.1", int(port)))
            listener.listen(32)
            self.port = listener.getsockname()[1]
            fd = listener.fileno()
            self.proc = subprocess.Popen(
                ["unshare", "--user", "--map-root-user", "--net", "--", sys.executable, str(Path(__file__).resolve()),
                 str(fd), device, executable], cwd=cwd, env=env, stdin=subprocess.PIPE,
                stdout=subprocess.PIPE, text=True, pass_fds=(fd,))
        try:
            if not select.select([self.proc.stdout], [], [], 20)[0]:
                raise RuntimeError("isolated device startup timed out")
            line = self.proc.stdout.readline().strip()
            if not line.startswith("net:["):
                raise RuntimeError("isolated device failed to start")
            self.network_identity = line
        except BaseException:
            self.close()
            raise

    def close(self):
        if not self.proc.stdin.closed:
            self.proc.stdin.close()
        try:
            self.proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            self.proc.kill()
            self.proc.wait()
        self.proc.stdout.close()


def connect(connection, port):
    # connect() targets the device namespace's private loopback; bytes are forwarded unchanged.
    with connection:
        try:
            with socket.create_connection(("127.0.0.1", port), timeout=10) as upstream:
                sockets = {connection: upstream, upstream: connection}
                while sockets:
                    readable, _, _ = select.select(list(sockets), [], [], 12)
                    if not readable:
                        return
                    for source in readable:
                        data = source.recv(16384)
                        peer = sockets[source]
                        if data:
                            peer.sendall(data)
                        else:
                            peer.shutdown(socket.SHUT_WR)
                            del sockets[source]
        except OSError:
            return


def serve(fd, device, executable):
    subprocess.run(["ip", "link", "set", "lo", "up"], check=True)
    with socket.socket(fileno=fd) as listener:
        with closing(Server("DeviceEndpoint", [device, "0", executable], Path.cwd(), os.environ)) as node:
            print(os.readlink("/proc/self/ns/net"), flush=True)
            while True:
                ready, _, _ = select.select([sys.stdin, listener], [], [])
                if sys.stdin in ready:
                    return
                connection, _ = listener.accept()
                threading.Thread(target=connect, args=(connection, node.port), daemon=True).start()


if __name__ == "__main__":
    serve(int(sys.argv[1]), sys.argv[2], sys.argv[3])
