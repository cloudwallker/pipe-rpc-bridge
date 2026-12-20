# Pipe RPC Bridge

A Java bridge for Pi’s Linux stdio RPC. Through an account-scoped relay, users can send text tasks to their own computers, watch replies arrive and retrieve the final result. Each task gets a fresh Pi process. The bridge also supports concurrent RPC requests, tool outcome tracking and supervised process-tree cleanup.

**New to this repository?** The shared guide traces one task from client to Pi, connects each topic to its source and tests, and describes the environments covered by published results. Give it to an agent with repository access. The Claude Code and Gemini CLI entry files import it. To check a new machine, run `python3 scripts/doctor.py` (Windows: `py -3 scripts/doctor.py`). [Project guide and learning materials (中文)](AGENTS.md)

Desktop 0.1.3 bundles the same 12 Chinese handbook topics as the CLI. Open **离线查阅手册** on the login screen to select a topic, add a question and copy the full prompt into another AI. After connecting an account, use the task form to send the previewed text to a selected Pi device. For command-line use, start with `python3 scripts/project-context.py --list`. [Desktop guide](docs/desktop.md)

The Chinese field guide covers 17 workflows, from requirements, accessibility and database migrations to research, spreadsheet analysis and team handoffs. Each includes inputs, an example, an acceptance check and a fallback for limited tooling. [Read the handbook (PDF)](docs/coding-agent-skills.zh-CN.pdf) · [Copy the prompts (Markdown)](docs/coding-agent-prompts.zh-CN.md)

With a provisioned relay account, use `python3 scripts/pi-task.py devices` to list your computers. The `submit` command returns a JSON task handle. Another client on the same account can use `result` to read its state or `watch` to follow its progress. [Task handoff example (中文)](docs/tasks.zh-CN.md#跨环境交接一份任务)

The Electron desktop client connects to this relay with a provisioned account credential. The Linux workflow builds AMD64 and ARM64 Debian packages and signs an APT snapshot. [Desktop setup and distribution](docs/desktop.md)

The upgrade test moves from 0.1.2 to 0.1.3 through a signed loopback HTTPS repository while two Pi tasks are running. It checks the resumed task identity, cursor and result on each native architecture. [Upgrade procedure and checks](docs/desktop-upgrade.zh-CN.md)

Electron 控制端可向名下电脑上的 Pi 发文本任务、续看进度、取结果和取消。Linux 发行流水线构建双架构 DEB、签署 APT 索引并验签安装。[中文文档](README_ZH.md)

[System architecture and Linux distribution guide (中文)](docs/technical-reference.zh-CN.md) · [Code review and verification results (中文)](docs/code-review-2026-11-29.zh-CN.md)

Linux regression tests cover concurrent builds in one checkout and the loss of one account's progress connection while another account completes its task. [Test procedure and results](docs/validation.zh-CN.md)

![Desktop task view showing a test device, streamed progress and its final answer](docs/images/desktop.png)

## Quick start

The desktop UI uses a provisioned account and an existing relay. From `desktop/`, run `npm ci`, `npm test` and `npm start` with Node 24. The steps below exercise the bridge on Linux.

![Java sends requests on stdin, reads responses and events from stdout, and drains stderr independently](docs/images/stdio-flow.png)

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

Register each device and its owner, supply the account and device credentials, and configure a text model on the device. With the relay running and the user's credential in `PI_ACCOUNT_CREDENTIAL`, the command below submits a task, emits progress events on stderr and prints the final answer on stdout. Its session and task IDs let the owner reconnect to the same work. A device's ownership can change without transferring the previous owner's task history. [Task API and client](docs/tasks.zh-CN.md)

```bash
printf '%s' 'Summarize this decision in one line: the release moves to Friday.' | python3 scripts/pi-task.py --device desk run
```

Both the relay and device endpoint listen on loopback. Connect separate machines using an externally configured HTTPS reverse proxy or authenticated tunnel. The tests run separate JVMs on one Linux host. They verify that another account cannot cancel an active tool, that the owning account can, and that the relay rejects untrusted certificates and hostnames that fail verification. [Local TLS check](tests/tls_checks.py) · [Setup and HTTP examples](docs/remote-control.zh-CN.md) · [Validation results](docs/validation.zh-CN.md)

Run the full suite with `bash scripts/verify-all.sh "$(command -v pi)"` on a Linux host with the user service manager, OpenSSL and the JDK tools available.

Check a handbook excerpt and question against the relay's UTF-16 prompt limit, including the exact remaining capacity for over-limit drafts.

```sh
python scripts/project-context.py overview --budget
```

Use `python3 scripts/project-context.py --find desktop` to filter the offline topic list by a case-insensitive key or Chinese heading fragment.

For multiline questions, pipe UTF-8 text to `python scripts/project-context.py tasks --question-stdin`. A leading BOM and one final LF or CRLF are stripped. Add `--budget` to measure the assembled prompt without printing its contents.

`python scripts/project-context.py --search verify-all.sh` searches the handbook excerpts, keys and headings offline, ignoring case. The output lists only matching keys and titles. Use `--find` to restrict matching to the catalog.

Repeat `--search` to require every term in a single topic. Each term may match its key, title or excerpt. The exporter reads the local handbook at most once and prints matching catalog rows in source order.

```console
python scripts/project-context.py --search verify --search verify-all.sh
```

Use `python scripts/project-context.py --catalog-json` to plan a question offline. Each entry contains the key, title, prompt size and `question_units` left after the question separator and final newline, measured in UTF-16 units. Combine with `--find` or repeated `--search` to narrow the list.
