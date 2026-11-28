# Pipe RPC Bridge

Java 通过 Linux 标准输入输出管道与 Pi 通信。同一个 Pi 会话支持并发请求，工具执行期间能区分取消、断线与已确认结果。使用 systemd 启动会话后，JVM 退出时会同时回收其进程树。可选的 HTTP 服务允许账号查看和取消自己名下的设备会话。

A Java client for Pi’s Linux stdio RPC, with concurrent requests, tool cancellation and disconnect handling, process-tree cleanup, and account-scoped device control. [English documentation](README.md)

![Java 通过 stdin 发送命令，从 stdout 读取响应与事件，另用线程持续读取 stderr](docs/images/stdio-flow.png)

## 快速开始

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

管理员预配设备、归属账号和两类独立凭据。账号经认证后能列出自己名下的设备、读取各自的运行状态，并针对当前会话实例（epoch）发起取消。先查询状态取出 epoch，再提交取消。每个 epoch 至多转交一次取消请求，设备端重启后会拒绝旧 epoch。Pi 接受取消后，仍要通过工具结果或收据核实已经发生的写入。

中继和设备端均监听本机回环地址。跨机器连接需要另行配置 HTTPS 反向代理或经过认证的隧道。远程测试在同一 Linux 主机上启动独立的设备 JVM，验证跨账号取消活动工具被拒绝、设备所属账号取消成功，以及中继对不受信证书和错误主机名的拒绝行为。[回环 TLS 测试](tests/tls_checks.py) · [账号、设备与 HTTP 示例](docs/remote-control.zh-CN.md) · [实测记录](docs/validation.zh-CN.md)

具备上述 Linux 用户服务、OpenSSL 和 JDK 工具时，可用 `bash scripts/verify-all.sh "$(command -v pi)"` 一次执行完整测试。
