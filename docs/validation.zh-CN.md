# 验证记录

2026-11-28，在空构建目录从源码编译并执行全套脚本。8 组共 57 条 `PASS`，脚本退出码为 0。各组分别为基础协议 24 条、会话及取消入队 7 条、工具 9 条、设备夹具 6 条、真实 Pi 设备 4 条、HTTPS 2 条、进程树 3 条和独立设备托管 2 条。[完整控制台输出](test-output.txt) · [一键复跑脚本](../scripts/verify-all.sh)

实测环境为 Ubuntu 24.04.3 LTS（WSL2）、Linux 6.18.58.1、OpenJDK 21.0.12.1（以 `--release 17` 编译）、Python 3.12.3、Node.js 24.15.0、Pi 1.6.1、systemd 255 和 cgroup v2。HTTPS 用例使用 OpenSSL 3.0.13 和 JDK 的 `keytool`。以下是可复跑的集成检查及其观察值。Pi 的模型输出来自离线预设提供方，所有收据均写入测试临时目录。

| 测什么 | 用什么测 | 实际观察 |
| --- | --- | --- |
| 原有协议和进程行为 | `verify.sh`，23 个本地检查，再连接真实 Pi | 全部通过。包括按行分帧、畸形响应、超时、stderr 压力、退出码、无法启动进程，以及真实 Pi 的状态和消息查询。 |
| 同一会话同时请求 | 8 个 Java 线程、一个真实 Pi | 4 次状态查询和 4 次消息查询各自拿到正确类型的回复，8 个 ID 唯一，4 份状态报告相同的 Pi 会话 ID，Pi 正常退出。 |
| 乱序、断线和背压 | 可控 RPC 子进程 | 先收齐 8 条命令，再反序回复并交错发出事件，调用方仍然正确。4 个请求在途时断线，4 个等待者全部失败。事件积压到第 129 条时会话显式报错。子进程停止读取 stdin 时，32 个请求到达上限，第 33 个被拒，关闭后直接子进程消失。 |
| 取消在入队前后失败 | 真实 Java HTTP 设备端和可控制应答的 RPC 进程 | 32 个在途请求占满队列时取消返回 503；容量恢复后同一会话重试得到 200，再次重复得到 409。已经派发但回执丢失时返回 503，随后重复请求得到 409。两个场景设备均只收到一次取消。 |
| 工具执行期间的取消和断线 | 真实 Pi 执行固定工具，按 `toolCallId` 对照事件与收据 | 九项均通过，每项工具实际进入一次。写入前取消留下 0 份收据，写入后取消留下 1 份。结束事件前断线显示 `UNKNOWN`，结束事件已收到时保留已知结果。包括实际关闭 Unix 域套接字、取消回执丢失和经中继取消活动工具。 |
| 两个账号、三台逻辑设备 | 两个账号中继身份、三个独立设备 JVM，先用夹具再用真实 Pi | A 只列出两台自己的设备，B 只列出自己的一台。跨账号查询和取消均得到 404，两次并发取消得到 200 与 409，夹具只记录一次取消。目标离线时另一账号仍可查询，目标重启后旧会话的取消得到 409。 |
| 一个账号占满并发额度 | 可控设备延迟状态响应 | 一台设备占用 2 个名额后额外请求得到设备级 429。两台设备合计占用该账号的 4 个名额时，额外请求得到账号级 429。另一账号仍可查询；释放等待请求后原设备恢复。 |
| 独立设备端长时间接收事件 | 固定设备在状态查询前逐条发送 160 个异步事件 | 独立启动器持续消费事件，随后连续两次状态查询成功，会话标识保持一致。嵌入模式的事件由宿主应用消费。 |
| HTTPS 设备入口 | 临时 TLS 反向代理、真实 Pi、JVM 信任库 | 未受信证书和主机名不匹配均得到 502，代理没有收到 HTTP 请求。受信证书和主机名匹配时，状态查询和取消都成功；代理只收到设备凭据。 |
| JVM 退出后的整树回收 | 每例两个独立 systemd 用户服务；目标 JVM、子进程及自行 `setsid()` 并忽略 TERM 的孙进程 | 正常退出、仅向 JVM 发 SIGTERM、仅向 JVM 发 SIGKILL，三种情况均通过。目标 cgroup 清空或移除，三者原始进程身份消失；对照会话随后正常完成查询。 |
| 目标退出对另一台设备的影响 | 同时托管两个真实 Pi 和两个 JVM | 用 pidfd 向其中一个 JVM 发 SIGKILL，目标整组被回收，另一设备仍可在原会话查询。错用另一设备的凭据得到 401；Pi 子进程环境、服务命令行和启动记录均未携带设备凭据。 |

活动工具的账号联测还同时核对了 HTTP 观察值和设备观察值。任务暂停在写入前时，另一有效账号用正确的设备名和会话标识仍收到 404。所属账号取消收到 200，重复取消收到 409，状态随后变回空闲。设备端的工具结束事件报告错误，回合报告已取消，最终收据为 0。[九项工具事件与收据记录](tool-execution.zh-CN.md)

### 复跑命令

在仓库根目录执行。先把 Pi 1.6.1 和与它兼容的 Node 放入 PATH；`pi_bin` 取可执行文件的绝对路径。首次构建会获取固定 SHA-256 的 Jackson JAR。完整树回收测试需要 systemd 254+ 的用户管理器、cgroup v2、可用的 pidfd 和用户服务日志。

可用 `bash scripts/verify-all.sh "$(command -v pi)"` 一次执行全部检查，任一分组失败都会以非零状态退出。以下是各分组的单独入口。

```bash
set -e
pi_bin=$(command -v pi)
"$pi_bin" --version
bash verify.sh "$pi_bin"
python3 tests/session_checks.py "$pi_bin"
python3 tests/tool_checks.py "$pi_bin"
python3 tests/remote_checks.py
python3 tests/remote_checks.py "$pi_bin"
python3 tests/tls_checks.py "$pi_bin"
python3 tests/tree_checks.py
python3 tests/supervised_devices.py "$pi_bin"
```

`verify.sh`、`session_checks.py` 和 `tool_checks.py` 会构建 Java 代码。单独运行其他脚本前先执行 `bash build.sh`。未安装 Pi 时也可单独运行 `bash verify.sh`、`python3 tests/session_checks.py`、`python3 tests/remote_checks.py`，以及具备 systemd 条件时的 `python3 tests/tree_checks.py`。

### 如何解读结果

- **工具实际是否写入**由工具所在系统确认。控制端丢失响应后保留未知状态，避免把同一次操作自动重放。测试中每项只执行一次，外部业务要支持重试仍需在写入端使用稳定业务 ID 和幂等约束。[工具文档](tool-execution.zh-CN.md)
- **整树清理**由独立于 JVM 的 systemd 用户管理器执行，覆盖仍在该服务 cgroup 内的后代。若顽固孙进程需要在两秒后强杀，systemd 可能报告停止超时，即便主任务已经正常完成。脚本分别检查任务结果、最终进程身份和 cgroup。直接执行 Java 时只能依赖直接子进程管理。[启动器](../scripts/run-session.sh) · [systemd 终止流程](https://www.freedesktop.org/software/systemd/man/latest/systemd.kill.html)
- **多电脑拓扑**在一台 Linux 主机上用隔离的 Pi/JVM 实例和本地 TLS 代理复现。公网、真实设备休眠或断电、跨物理电脑的实际时延，以及大量同时在线设备的容量未压测。中继使用预配账号和设备，当前对外提供名下设备清单、状态和会话取消。[部署文档](remote-control.zh-CN.md)
