# 验证记录

## 跨环境客户端与任务交接

在本机 Windows 原生 Python 和 WSL 的回环环境中，分别检查环境报告、设备列表、提交后立即返回、按原 ID 重试以及一次读取任务状态。客户端用 UTF-8 管道传中文和表情。环境检查在 Windows 上把本地后端测试指向 WSL，控制端可独立使用。[环境检查测试](../tests/test_doctor.py) · [客户端测试](../tests/test_task_cli.py)

另用真实 Java 中继和两个 Pi 1.6.1 进程执行双账号测试。两个客户端并发提交相同 UUID，各自的设备列表及最终结果分别匹配自己的输入。两边尝试读取对方结果均收到 404，每份输入只执行了一次。普通网络下 9 项通过，独立网络命名空间下 10 项通过。[双账号联测](../tests/task_checks.py) · [Windows、macOS、Linux 持续验证](https://github.com/cloudwallker/pipe-rpc-bridge/actions/workflows/portable-client.yml)

## 同目录构建与控制端断线

2026-11-29，在 Ubuntu 24.04.3 WSL2 上运行完整 Linux 矩阵，13 组共 90 项通过，包含独立网络命名空间的 9 项断言。另行运行 120 秒任务时限用例，确认引擎返回未知结果并回收超时子进程，两条命令均以 0 退出，合计 **91 项通过**。桌面协议单测另有 6/6 通过。[逐项控制台输出](test-output-build-transport.txt) · [构建与联测提交](https://github.com/cloudwallker/pipe-rpc-bridge/commit/e52860c9afd8ceef5bc43a3da5227aa058008503)

| 场景 | 复现条件 | 修复后的实测结果 |
| --- | --- | --- |
| 两个冷构建同时取依赖 | 两个 `build.sh` 共用目标目录，夹具从已校验缓存复制相同的 JAR 字节，停在第一份依赖只写了四个字节时 | 旧版共用同一个 `.jar.part`，其中一个构建在移动文件时失败。新版在独立暂存位置完成校验，两次构建都成功。 |
| 两个编译器写 class 时启动或继续使用 JVM | 在两个编译器写出不完整的 `DeviceEndpoint.class` 后暂缓编译，让一个新 JVM 及一个已经启动的 JVM 加载设备类与 Jackson 类 | 旧版的新 JVM 报 `ClassFormatError: Truncated class file`。修复后两个 JVM 都成功加载，随后两个真实的 `javac` 均编译完成。 |
| 编译报错时继续运行旧产物 | 记录所有现有 class 的 SHA-256，加入语法错误的 Java 源码，再运行构建 | 构建返回非零，所有旧 class 的摘要保持一致，原目录中的无关文件仍在，新 JVM 能正常加载。上述三项在 WSL 原生临时目录与 Windows 挂载卷各通过一次。 |
| 一个账号在读进度时断线 | 两个账号、两个真实 Pi 1.6.1 进程、同一 Java 中继、相同任务 UUID。两个客户端先读到自己的首段进度。夹具在 Java 已响应后关闭 A 的回程连接 | A 两次读取遇到传输错误。在回程仍断开的时间内，B 正常读完并取得 274，另一个本地观察者确认 A 的设备已完成。A 用原凭据重连，从原游标续读，前后两段恰好拼成完整文本，所得结果为 42。模型调用记录中每个输入各出现一次。 |

构建用例通过缓存固定下载内容和并发时序。断线用例用回环 TCP、真实 Java/Pi 和本地确定性模型，覆盖控制端失去回程时的续读及账号隔离。独立网络命名空间、桌面窗口和签名包升级另有验收。[构建回归](../tests/build_concurrency.py) · [断线与取消回归](../tests/desktop-pi.cjs) · [桌面升级](desktop-upgrade.zh-CN.md)

同一提交在 GitHub 原生 Ubuntu 24.04 的后端作业中产生 **82 条 PASS**，包括并行构建、控制端断线和完整 120 秒时限。runner 跳过了需要普通用户网络命名空间的 9 项，这 9 项已在上述 WSL 运行中通过。[后端作业日志](https://github.com/cloudwallker/pipe-rpc-bridge/actions/runs/46238312563/job/141269213579)

该提交的桌面工作流共 7 个作业成功。x64 与 ARM64 各自原生构建，两份包进入同一个私有测试签名归档，然后在各自架构上分别完成新装和任务执行中的 0.1.1 → 0.1.2 升级。这次 push 走测试签名流程，正式签名推广作业按条件跳过。[完整工作流](https://github.com/cloudwallker/pipe-rpc-bridge/actions/runs/46238312597) · [x64 在途升级](https://github.com/cloudwallker/pipe-rpc-bridge/actions/runs/46238312597/job/141270410740) · [ARM64 在途升级](https://github.com/cloudwallker/pipe-rpc-bridge/actions/runs/46238312597/job/141270410712)

## 历次完整运行

2026-11-29，0.1.2 在 WSL2 上复跑完整后端矩阵，11 组产生 85 条 PASS，独立网络命名空间用例已执行。另跑 120 秒时限，确认超时子进程回收，合计 86 条。用单独的构建目录执行桌面客户端、Java 中继和两个真实 Pi 的联测，两个账号同 UUID 得到各自的 42、274，取消一方后另一方正常。私有测试源另有 17 条 APT 断言。[0.1.2 逐项输出](test-output-0.1.2.txt) · [缺陷与回归对照](code-review-2026-11-29.zh-CN.md)

同一修复提交在 GitHub 原生 Ubuntu 24.04 后端作业得到 77 条 PASS，含三项后端回归、SIGKILL 后的整树回收和完整 120 秒时限。该 runner 不支持测试所需的普通用户网络命名空间，显式跳过一组 9 条断言；上面的 WSL 运行覆盖了这一组。[后端 CI 作业](https://github.com/cloudwallker/pipe-rpc-bridge/actions/runs/46234529017/job/141257517518)

2026-11-28，在空构建目录从源码编译。主脚本在 11 个分组打印 82 条 `PASS`，其中双账号任务在普通网络运行 8 项、独立网络命名空间运行 9 项；主脚本退出码为 0。另外单独实跑 120 秒任务时限用例并通过。两次运行合计 83 条 `PASS`。[逐项控制台输出](test-output.txt) · [主测试脚本](../scripts/verify-all.sh)

实测环境为 Ubuntu 24.04.3 LTS（WSL2）、Linux 6.18.58.1、OpenJDK 21.0.12.1（以 `--release 17` 编译）、Python 3.12.3、Node.js 24.15.0、Pi 1.6.1、systemd 255 和 cgroup v2。HTTPS 用例使用 OpenSSL 3.0.13 和 JDK 的 `keytool`。以下是可复跑的集成检查及其观察值。Pi 的模型输出来自离线预设提供方，所有收据均写入测试临时目录。

| 测什么 | 用什么测 | 实际观察 |
| --- | --- | --- |
| 两账号同时给各自设备发任务 | 两个独立的 Pi 1.6.1，离线模型根据各自的中文输入算术，两份任务故意使用同一个 UUID | 双方都在放行前读到独有的文本片段，状态同为 `running`。续读所得全部文本与各自最终答案逐字一致，一边得到 42，另一边得到 274。重提同一任务各只进入模型一次。 |
| 多账号访问与设备改绑 | 中继双向发送对方设备的请求、伪造归属头、重启中继改绑设备；另重启一台设备 | 对方的提交、进度、结果和取消均被拒绝。取消一方后另一方继续并给出正确答案。新所有者用原任务完整地址也读不到旧记录，旧实例 URL 在设备重启后失效。 |
| 不同网络栈与真实客户端 | 两台逻辑设备分别置于 Linux 用户和网络命名空间，第三个网络栈运行中继，通过测试隧道连到各自的回环服务 | 核对三者网络命名空间不同，然后重跑双账号完整矩阵。命令行客户端在 stderr 输出本任务的进度，stdout 仅输出匹配的最终答案，按游标续看正确。 |
| 边界与信息过滤 | 向真实 Java 引擎提供可控 RPC 进程 | 通过错误分类、确认丢失、事件环淘汰、分页、中文及表情分段、输出上限、取消后接新任务、旧任务 410 防重放等检查。外部错误正文和内部思考没有进入公开结果。 |
| 已接收任务但一直没有终态 | 可控 RPC 进程确认 prompt 后保持连接，在实际 120 秒时限内持续等待 | 引擎将结果记作 `unknown / task_timeout`，检查原始子进程身份已被回收。可单独运行 `python3 tests/task_engine_checks.py --deadline`。 |
| 原有协议和进程行为 | `verify.sh`，23 个本地检查，再连接真实 Pi | 全部通过。包括按行分帧、畸形响应、超时、stderr 压力、退出码、无法启动进程，以及真实 Pi 的状态和消息查询。 |
| 同一会话同时请求 | 8 个 Java 线程、一个真实 Pi | 4 次状态查询和 4 次消息查询各自拿到正确类型的回复，8 个 ID 唯一，4 份状态报告相同的 Pi 会话 ID，Pi 正常退出。 |
| 乱序、断线和背压 | 可控 RPC 子进程 | 先收齐 8 条命令，再反序回复并交错发出事件，调用方仍然正确。4 个请求在途时断线，4 个等待者全部失败。事件积压到第 129 条时会话显式报错。子进程停止读取 stdin 时，32 个请求到达上限，第 33 个被拒，关闭后直接子进程消失。 |
| 取消在入队前后失败 | 真实 Java HTTP 设备端和可控制应答的 RPC 进程 | 32 个在途请求占满队列时取消返回 503；容量恢复后同一会话重试得到 200，再次重复得到 409。已经派发但回执丢失时返回 503，随后重复请求得到 409。两个场景设备均只收到一次取消。 |
| 工具执行期间的取消和断线 | 真实 Pi 执行固定工具，按 `toolCallId` 对照事件与收据 | 九项均通过，每项工具实际进入一次。写入前取消留下 0 份收据，写入后取消留下 1 份。结束事件前断线显示 `UNKNOWN`，结束事件已收到时保留已知结果。包括实际关闭 Unix 域套接字、取消回执丢失和经中继取消活动工具。 |
| 两个账号、三台逻辑设备 | 两个账号中继身份、三个独立设备 JVM，先用夹具再用真实 Pi | A 只列出两台自己的设备，B 只列出自己的一台。跨账号查询和取消均得到 404，两次并发取消得到 200 与 409，夹具只记录一次取消。目标离线时另一账号仍可查询，目标重启后旧会话的取消得到 409。 |
| 一个账号占满并发额度 | 可控设备延迟状态响应 | 一台设备占用 2 个名额后额外请求得到设备级 429。两台设备合计占用该账号的 4 个名额时，额外请求得到账号级 429。另一账号仍可查询；释放等待请求后原设备恢复。 |
| 独立设备端长时间接收事件 | 固定设备在状态查询前逐条发送 160 个异步事件 | 独立启动器持续消费事件，随后连续两次状态查询成功，会话标识保持一致。嵌入模式的事件由宿主应用消费。 |
| HTTPS 设备入口 | 临时 TLS 反向代理、真实 Pi、JVM 信任库 | 未受信证书和错误主机名在 HTTP 前被拒绝。受信时任务正文、进度、续读和算术答案正常，代理收到设备凭据和中继绑定的账号。篡改应答账号或任务 ID 均返回 502，恢复后原任务结果仍正确。 |
| JVM 退出后的整树回收 | 每例两个独立 systemd 用户服务；目标 JVM、子进程及自行 `setsid()` 并忽略 TERM 的孙进程 | 正常退出、仅向 JVM 发 SIGTERM、仅向 JVM 发 SIGKILL，三种情况均通过。目标 cgroup 清空或移除，三者原始进程身份消失；对照会话随后正常完成查询。 |
| 目标退出对另一台设备的影响 | 同时托管两个真实 Pi 和两个 JVM | 用 pidfd 向其中一个 JVM 发 SIGKILL，目标整组被回收，另一设备仍可在原会话查询。错用另一设备的凭据得到 401；Pi 子进程环境、服务命令行和启动记录均未携带设备凭据。 |

活动工具的账号联测还同时核对了 HTTP 观察值和设备观察值。任务暂停在写入前时，另一有效账号用正确的设备名和会话标识仍收到 404。所属账号取消收到 200，重复取消收到 409，状态随后变回空闲。设备端的工具结束事件报告错误，回合报告已取消，最终收据为 0。[九项工具事件与收据记录](tool-execution.zh-CN.md)

### 复跑命令

在仓库根目录执行。先把 Pi 1.6.1 和与它兼容的 Node 放入 PATH；`pi_bin` 取可执行文件的绝对路径。首次构建会获取固定 SHA-256 的 Jackson JAR。完整树回收测试需要 systemd 254+ 的用户管理器、cgroup v2、可用的 pidfd 和用户服务日志。

可用 `bash scripts/verify-all.sh "$(command -v pi)"` 一次执行主测试矩阵，任一分组失败都会以非零状态退出。以下是各分组的单独入口。两分钟的时限用例按上表命令另行执行。

```bash
set -e
pi_bin=$(command -v pi)
"$pi_bin" --version
bash verify.sh "$pi_bin"
python3 tests/build_concurrency.py
python3 tests/session_checks.py "$pi_bin"
python3 tests/tool_checks.py "$pi_bin"
python3 tests/remote_checks.py
python3 tests/remote_checks.py "$pi_bin"
python3 tests/task_engine_checks.py
python3 tests/task_checks.py "$pi_bin"
python3 tests/desktop_pi.py "$pi_bin"
python3 tests/task_checks.py "$pi_bin" --isolated-devices
python3 tests/tls_checks.py "$pi_bin"
python3 tests/tree_checks.py
python3 tests/supervised_devices.py "$pi_bin"
```

`verify.sh`、`session_checks.py` 和 `tool_checks.py` 会构建 Java 代码。单独运行其他脚本前先执行 `bash build.sh`。未安装 Pi 时也可单独运行 `bash verify.sh`、`python3 tests/session_checks.py`、`python3 tests/remote_checks.py`，以及具备 systemd 条件时的 `python3 tests/tree_checks.py`。

### 如何解读结果

- **工具实际是否写入**由工具所在系统确认。控制端丢失响应后保留未知状态，避免把同一次操作自动重放。测试中每项只执行一次，外部业务要支持重试仍需在写入端使用稳定业务 ID 和幂等约束。[工具文档](tool-execution.zh-CN.md)
- **整树清理**由独立于 JVM 的 systemd 用户管理器执行，覆盖仍在该服务 cgroup 内的后代。若顽固孙进程需要在两秒后强杀，systemd 可能报告停止超时，即便主任务已经正常完成。脚本分别检查任务结果、最终进程身份和 cgroup。直接执行 Java 时只能依赖直接子进程管理。[启动器](../scripts/run-session.sh) · [systemd 终止流程](https://www.freedesktop.org/software/systemd/man/latest/systemd.kill.html)
- **多电脑拓扑**在一台 Linux 主机上用独立的 Pi/JVM 和网络命名空间复现。HTTPS 链路另用受信反向代理验证。公网、实机休眠或断电、跨物理机时延和大规模在线容量未压测。独立命名空间检查需要 Linux 无特权用户与网络命名空间以及 `iproute2`；不具备条件时主脚本会显式输出 `SKIP isolated-tasks`。[部署文档](remote-control.zh-CN.md) · [远程任务指南](tasks.zh-CN.md)
