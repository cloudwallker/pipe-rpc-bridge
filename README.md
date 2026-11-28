# Pipe RPC Bridge

A Java client for Pi’s Linux stdio RPC. It multiplexes requests in one Pi session, tracks tool outcomes across cancellation or disconnect, and can run a session in a systemd unit that reclaims its process tree. An optional HTTP relay lets an account check or cancel its own device sessions.

Java 通过 Linux 管道与 Pi 通信，支持同一会话并发、工具取消与断线处理、进程树回收，以及按账号查询和取消设备会话。[中文文档](README_ZH.md)

![Java sends requests on stdin, reads responses and events from stdout, and drains stderr independently](docs/images/stdio-flow.png)

## Quick start

From the repository root on Linux or WSL, use JDK 17+, Bash, GNU coreutils, curl, and Python 3. The first build downloads Jackson JARs from Maven Central and verifies their SHA-256 checksums. The following checks use local fixtures.

```bash
bash verify.sh
python3 tests/session_checks.py
python3 tests/remote_checks.py
```

To include a real Pi process, use Pi 1.6.1 on your PATH or install it into a temporary directory with Node.js 22.19+. The tool test uses Pi’s offline scripted model and a local receipt file. It needs no model account. [Pi package manifest](https://github.com/earendil-works/pi/blob/v1.6.1/packages/coding-agent/package.json)

```bash
pi_prefix=$(mktemp -d)
npm install --prefix "$pi_prefix" --ignore-scripts @earendil-works/pi-coding-agent@1.6.1
pi_bin="$pi_prefix/node_modules/.bin/pi"
bash verify.sh "$pi_bin"
python3 tests/session_checks.py "$pi_bin"
python3 tests/tool_checks.py "$pi_bin"
python3 tests/remote_checks.py "$pi_bin"
```

## What each check establishes

| Scenario | Observable result |
| --- | --- |
| Concurrent requests in one session | Eight Java callers share one real Pi process. The state replies identify one session. A fixture holds all eight requests, returns them in reverse order, and interleaves events. Unknown response IDs, event-buffer overflow, and EOF with replies outstanding surface as errors. [Session checks](tests/SessionChecks.java) |
| Tool cancellation or disconnect | Pi executes a local tool through its real event loop. Cancelling before a write leaves no receipt. Cancelling after the write can leave a receipt even when the tool reports an error. Losing the connection before the end event leaves the client with an unknown outcome. [Nine tool checks](docs/tool-execution.zh-CN.md) |
| JVM exit and process-tree cleanup | The launcher gives each JVM its own systemd user service. On normal exit, SIGTERM, or SIGKILL, systemd reclaims descendants in the service cgroup, including a detached child that ignores SIGTERM. The peer service completes its own requests. [Launcher](scripts/run-session.sh) · [Tree checks](tests/tree_checks.py) |

For the process-tree check, use a running systemd 254+ user manager with cgroup v2, Python 3.9+ on a kernel with pidfd support, and access to your user service journal. Run `bash build.sh`, then `python3 tests/tree_checks.py`. To use the same supervisor with Pi, run `bash scripts/run-session.sh --pi "$pi_bin"`. A direct Java invocation manages its immediate child. [Technical guide](docs/guide.zh-CN.md) · [Validation results](docs/validation.zh-CN.md)

## Account and device control

Register each device, its owner, and separate account and device credentials in the relay configuration. An authenticated account can list its devices, read a device’s current state, and forward at most one cancellation to Pi per session instance (epoch). Read the epoch from the state response before cancelling. A restarted device endpoint creates a new epoch and rejects the old one. An accepted cancellation confirms that Pi answered the command. Use the tool result or its receipt to establish whether a write occurred.

Both the relay and device endpoint listen on loopback. Connect separate machines using an externally configured HTTPS reverse proxy or authenticated tunnel. The tests run separate JVMs on one Linux host. They verify that another account cannot cancel an active tool, that the owning account can, and that the relay rejects untrusted certificates and hostnames that fail verification. [Local TLS check](tests/tls_checks.py) · [Setup and HTTP examples](docs/remote-control.zh-CN.md) · [Validation results](docs/validation.zh-CN.md)

Run the full suite with `bash scripts/verify-all.sh "$(command -v pi)"` on a Linux host with the user service manager, OpenSSL and the JDK tools available.
