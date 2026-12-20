# Pipe RPC Bridge

用户可按账号给自己电脑上的 Pi 发文本任务，在运行时查看回复片段，完成后取回结果。Java 在设备上通过 Linux 管道启动独立的 Pi 任务进程，同时提供会话并发、工具取消与断线处理，以及 systemd 进程树回收。

[完整技术手册](docs/technical-reference.zh-CN.md) · [代码复查与本轮验证结果](docs/code-review-2026-11-29.zh-CN.md)

**第一次看项目，或准备换一个 AI 接手时，从根目录的 `AGENTS.md` 开始。** 它沿一次任务串起控制端、中继和设备，逐项给出学习资料、源码、验证入口及实测范围。Claude Code 和 Gemini CLI 的项目入口都引用它。检查新电脑的环境可运行 `python3 scripts/doctor.py`（Windows 可用 `py -3 scripts/doctor.py`）。[项目导读与学习资料索引](AGENTS.md) · [Claude Code 导入说明](https://code.claude.com/docs/en/memory) · [Gemini CLI 导入说明](https://geminicli.com/docs/cli/gemini-md/)

**给只能收文字的 AI 提问**，在桌面端 0.1.3 登录页点“离线查阅手册”，从 12 个主题选一节，加上问题，复制完整预览即可。已连接账号时，也可以直接把预览发给选中的 Pi 设备。终端用 `python3 scripts/project-context.py --list` 查看同一份目录。[桌面操作](docs/desktop.zh-CN.md) · [命令行用法](AGENTS.md#给只能接收文本的-ai-提问)

按交付物查阅 17 个工作场景，涵盖需求规格、界面可访问性、接口兼容、数据迁移、发布验收、资料调研、表格分析和团队交接。每页给出输入、操作步骤、示例、验收方法及工具受限时的做法。[跨平台 Agent 技能与提示词手册（PDF）](docs/coding-agent-skills.zh-CN.pdf) · [直接复制 20 段中文提示词](docs/coding-agent-prompts.zh-CN.md)

已有账号和中继时，运行 `python3 scripts/pi-task.py devices` 查看名下设备。用 `submit` 提交后保存任务标识，换到另一台电脑后用 `result` 取一次当前结果，或用 `watch` 继续观察。[跨环境交接示例](docs/tasks.zh-CN.md#跨环境交接一份任务)

Linux 回归还覆盖同一检出目录的并行构建，以及一个账号的进度连接中途断开、另一个账号继续取回结果的场景。[复跑步骤与观察值](docs/validation.zh-CN.md)

Electron 桌面端使用已配发的账号凭据连接中继。Linux 发行流水线分别构建 amd64 和 arm64 的 DEB，并生成签名 APT 快照。[桌面端使用与发行](docs/desktop.zh-CN.md)

桌面端从 0.1.2 升级到 0.1.3 时，双架构验收会检查能否凭原账号和已保存的游标找回执行中的任务，并核对另一账号的结果。验收使用私有 HTTPS 测试源和两个运行离线模型的 Pi 进程。[在途任务升级验收](docs/desktop-upgrade.zh-CN.md)

Electron desktop and Java relay for account-scoped Linux Pi tasks, with dual-architecture DEB packaging and signed APT snapshots. [English documentation](README.md)

![桌面控制端展示测试设备、本次任务的执行进度与最终结果](docs/images/desktop.png)

## 快速开始

桌面端使用已配发的账号凭据连接中继。在 `desktop/` 中用 Node 24 依次运行 `npm ci`、`npm test`、`npm start`。下面的命令可单独验证设备侧 Java 桥接器。

![Java 通过 stdin 发送命令，从 stdout 读取响应与事件，另用线程持续读取 stderr](docs/images/stdio-flow.png)

在 Linux 或 WSL 的仓库根目录运行。准备 JDK 17 或以上版本、Bash、GNU coreutils、curl 和 Python 3。首次构建从 Maven Central 下载 Jackson JAR 并核对 SHA-256。以下三条命令使用本地测试进程。

```bash
bash verify.sh
python3 tests/session_checks.py
python3 tests/remote_checks.py
```

验证真实 Pi 时，可使用 PATH 中的 Pi 1.6.1，或用 Node.js 22.19 及以上版本安装到临时目录。工具测试使用离线模型脚本控制 Pi 的工具调用，在临时目录写入收据，无需模型账号。[Pi 包配置](https://github.com/earendil-works/pi/blob/v1.6.1/packages/coding-agent/package.json)

```bash
pi_prefix=$(mktemp -d)
npm install --prefix "$pi_prefix" --ignore-scripts @earendil-works/pi-coding-agent@1.6.1
pi_bin="$pi_prefix/node_modules/.bin/pi"
bash verify.sh "$pi_bin"
python3 tests/session_checks.py "$pi_bin"
python3 tests/tool_checks.py "$pi_bin"
python3 tests/remote_checks.py "$pi_bin"
```

## 三类故障如何验证

| 场景 | 可观察的结果 |
| --- | --- |
| 同一会话并发 | 8 个 Java 调用方共用一个真实 Pi 进程，状态查询均返回同一会话 ID。故障夹具收齐 8 条请求，再倒序回复，并在每条回复前插入事件。另测未知响应 ID、事件积压和 EOF。[同会话测试](tests/SessionChecks.java) |
| 工具执行中取消或断线 | 在真实 Pi 的工具循环中，写入前取消无收据，写入后取消则可能既有收据又收到工具错误。若先断线、未收到工具结束事件，客户端记录结果未知，重连后需凭调用 ID 查收据。[九项工具实测](docs/tool-execution.zh-CN.md) |
| JVM 退出后回收进程树 | 每个 JVM 独占一个 systemd 用户服务。测试让 JVM 正常退出、收到 SIGTERM 或收到 SIGKILL，均核对同一 cgroup 内的子孙进程消失，包括另建进程会话且忽略 SIGTERM 的后代。同时验证另一服务能完成自己的查询。[启动脚本](scripts/run-session.sh) · [进程树测试](tests/tree_checks.py) |

进程树测试需要 systemd 254 或以上版本、已运行的用户管理器、cgroup v2、Python 3.9 或以上版本、支持 pidfd 的 Linux 内核，以及本用户服务日志的读取权限。先执行 `bash build.sh`，再运行 `python3 tests/tree_checks.py`。实际托管 Pi 可使用 `bash scripts/run-session.sh --pi "$pi_bin"`。直接运行 Java 时，客户端负责回收直接子进程。[完整技术指南](docs/guide.zh-CN.md) · [实测记录](docs/validation.zh-CN.md)

## 多账号与多设备

先配置账号和设备的绑定、两类独立凭据，以及设备上 Pi 可用的文本模型。在控制端注入自己的 `PI_ACCOUNT_CREDENTIAL` 后，下面的命令会提交任务，在标准错误输出显示进度，在标准输出给出最终答案。记录会话和任务 ID 后可以重连续看。设备改绑后，旧账号的任务记录仍按原所有者隔离。[任务接口与客户端用法](docs/tasks.zh-CN.md)

```bash
printf '%s' '把这条通知缩成一句话：周五例会改到下午三点，地点不变。' | python3 scripts/pi-task.py --device desk run
```

中继和设备端均监听本机回环地址。跨机器连接需要另行配置 HTTPS 反向代理或经过认证的隧道。远程测试在同一 Linux 主机上启动独立的设备 JVM，验证跨账号取消活动工具被拒绝、设备所属账号取消成功，以及中继对不受信证书和错误主机名的拒绝行为。[回环 TLS 测试](tests/tls_checks.py) · [账号、设备与 HTTP 示例](docs/remote-control.zh-CN.md) · [实测记录](docs/validation.zh-CN.md)

具备上述 Linux 用户服务、OpenSSL 和 JDK 工具时，可用 `bash scripts/verify-all.sh "$(command -v pi)"` 一次执行完整测试。

在提交前查看手册摘录和问题实际占用的 UTF-16 单元数，超长草稿也能看到具体需要删减多少。

```sh
python scripts/project-context.py overview --budget
```

输入 `python3 scripts/project-context.py --find 升级` 可以按标题片段检索离线手册，也支持按英文主题键搜索。

将 UTF-8 多行问题通过管道传入 `python scripts/project-context.py tasks --question-stdin`，可避开终端参数转义。程序去除开头的 BOM 和末尾的一次 LF 或 CRLF。配合 `--budget` 可只查看拼接后的长度。

`python scripts/project-context.py --search verify-all.sh` 可离线搜索手册正文、主题键与标题，忽略大小写，仅返回匹配的主题键和标题。使用 `--find` 可将范围限定到目录。

重复传入 `--search` 可要求所有关键词出现在同一主题内。每个词可以分别命中主题键、标题或正文。工具最多读取一次本地手册，按原目录顺序输出匹配项。

```console
python scripts/project-context.py --search verify --search verify-all.sh
```

运行 `python scripts/project-context.py --catalog-json` 可查看各节主题键、标题、提示词长度及提问余量 `question_units`。余量按 UTF-16 代码单元计算，已扣除问题分隔符与末尾换行，可配合 `--find` 或多个 `--search` 筛选。
