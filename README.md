# Pipe RPC Bridge

A Java client for Pi's stdio RPC on Linux.

Run Pi as a subprocess, request its session state and message history, and verify that the process exits cleanly. The client keeps diagnostics separate from JSONL responses and applies a deadline to the exchange.

English | [中文](README_ZH.md)

[Quick start](#quick-start) · [Verification](#verification) · [Technical guide](docs/guide.zh-CN.md)

![Java sends requests on stdin, reads responses and events from stdout, and drains stderr on a separate thread](docs/images/stdio-flow.png)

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

The suite runs 20 subprocess scenarios and three entry-point checks. The Linux fixtures exercise fragmented UTF-8 and CRLF records, interleaved events, invalid and incomplete frames, response validation, and process shutdown. One child floods stderr before it replies. Another ignores the termination signal. The suite checks each exit status, the expected output, and direct-child cleanup.

The Pi 1.6.1 integration check queries a fresh session in WSL Ubuntu and verifies an idle state, zero messages, and a clean exit. Concurrent callers, provider-backed prompts, and recovery after host failure require separate integration tests. See the [coverage summary and deployment scenarios](docs/guide.zh-CN.md#验证边界与部署场景).

## Implementation

- [Java client](src/main/java/bridge/rpc/PipeRpcBridge.java) starts the child, reads and matches responses, and manages shutdown.
- [Python fixture](worker.py) serves two state queries and reproduces I/O and process failures.
- [Technical guide](docs/guide.zh-CN.md) covers the protocol, Linux pipe semantics, diagnostics, and deployment considerations in Chinese.

The client sends one request at a time and manages the direct child process. See the [Pi RPC reference](https://github.com/earendil-works/pi/blob/v1.6.1/packages/coding-agent/docs/rpc.md) for the upstream protocol.
