# Pipe RPC Bridge

A Java client for Pi's stdio RPC on Linux.

Run Pi as a subprocess, request its session state and message history, and verify that the process exits cleanly. The client keeps diagnostics separate from JSONL responses and applies a deadline to the exchange.

English | [中文](README_ZH.md)

[Quick start](#quick-start) · [Verification](#verification) · [Technical guide](docs/guide.zh-CN.md)

![Java sends JSONL to Pi stdin, receives JSONL from stdout, and redirects stderr to a temporary file](docs/images/stdio-flow.png)

## Quick start

Use Linux or WSL with JDK 17 or newer, Bash, `curl`, and GNU coreutils. Python 3.7 or newer runs the local fixtures. The first build downloads checksum-pinned Jackson JARs from Maven Central.

```bash
bash verify.sh
```

If Pi is on `PATH`, pass its executable path to include a real subprocess check. The check uses an isolated Pi configuration directory and Pi's `--no-session` and `--offline` options. It only sends `get_state` and `get_messages`.

```bash
bash verify.sh "$(command -v pi)"
```

To install the verified Pi version into an isolated prefix, use Node.js 22.19 or newer.

```bash
pi_prefix=$(mktemp -d)
npm install --prefix "$pi_prefix" --ignore-scripts @earendil-works/pi-coding-agent@1.6.1
bash verify.sh "$pi_prefix/node_modules/.bin/pi"
```

Requirements for the npm package are specified in [Pi's package manifest](https://github.com/earendil-works/pi/blob/v1.6.1/packages/coding-agent/package.json).

## Verification

The suite checks nine fixture scenarios, including event interleaving, heavy stderr output, shutdown output, a request deadline, early process exit, malformed stdout, an incorrect response ID, and an RPC error. It checks that each direct child has exited. With Pi 1.6.1, the real check verifies an idle session, zero messages, and a clean exit.

## Implementation

- [Java client](src/main/java/bridge/rpc/PipeRpcBridge.java) starts the child, reads and matches responses, and manages shutdown.
- [Python fixture](worker.py) serves two state queries and reproduces I/O and process failures.
- [Technical guide](docs/guide.zh-CN.md) covers the protocol, Linux pipe semantics, diagnostics, and deployment considerations in Chinese.

The client sends one request at a time and manages the direct child process. See the [Pi RPC reference](https://github.com/earendil-works/pi/blob/v1.6.1/packages/coding-agent/docs/rpc.md) for the upstream protocol.
