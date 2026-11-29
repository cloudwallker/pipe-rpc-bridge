# 代码复查与验证记录 · 2026-11-29

原始复查对象为 [0.1.1 的源码 cf24c8f](https://github.com/cloudwallker/pipe-rpc-bridge/tree/cf24c8f75151a7e70dc1ae393f6fb3681c01d112)。下面先列 0.1.2 的修复和验证入口，再保留原版的故障表现与触发行号。完整协议、启动方法和发行流程见[技术手册](technical-reference.zh-CN.md)。

## 0.1.2 修复与回归

后续复查在同目录重编时复现了依赖下载冲突和截断 class。构建脚本现已隔离未完成的写入，回归覆盖并行冷构建、JVM 延迟加载和编译失败。双账号桌面联测还增加了实际 TCP 读失败后凭原游标续看的场景。[复现条件与实测结果](validation.zh-CN.md)

本地完成 6/6 桌面协议单测、86 条 Linux 后端检查、两组双账号桌面网络客户端联测和 17 条 APT 检查。两份任务同时使用同一 UUID，账号各自得到匹配的进度和结果 42、274。为排除并行编译的干扰，桌面联测在单独的源码及 Java 输出目录运行。[逐项测试输出](test-output-0.1.2.txt)

修复提交 [26801e7](https://github.com/cloudwallker/pipe-rpc-bridge/commit/26801e76931f5e92956a59fc6bc4853699c320c7) 的两个工作流均通过。Linux 后端作业记录 77 条 PASS，独立网络命名空间用例由 WSL 覆盖。私有测试模式的双架构构建、归档、新装与升级共 7 个作业成功。正式签名和跨物理网络联测仍需目标部署环境。[Linux 后端 CI](https://github.com/cloudwallker/pipe-rpc-bridge/actions/runs/46234529017) · [双架构 CI](https://github.com/cloudwallker/pipe-rpc-bridge/actions/runs/46234528998) · [包摘要及各架构升级结果](desktop-upgrade.zh-CN.md)

| 复查项 | 修复行为与回归入口 |
| --- | --- |
| 1、4、5 · 桌面回执、观察和书签 | 连接中断、408 或 5xx 后先用原 ID 查询，显式重提沿用同一 ID 和原文。等待第二份提交时原任务仍可轮询和取消。书签写入失败后保留已显示页，重试写盘成功才推进游标。打包窗口测试分别注入 504、429 和文件写入错误，检查请求 ID、按钮状态、已显示文本和磁盘游标。[窗口用例](../tests/desktop-ui.cjs) |
| 2 · 状态 Pi 退出 | 独立端点保留原实例 ID，返回状态探针异常标记。CLI 通过原有的普通新建任务入口查状态、提交，再从独立任务进程拿到预期文本。[中继到设备的回归](../tests/remote_checks.py) |
| 3 · 启动回执前取消 | RPC 写入保持 prompt、abort 的顺序，等待启动回执时也能发一次 abort；启动回执丢失时使用已收到的结算。如果始终收不到结算，会在取消期限内结束等待。[任务引擎用例](../tests/TaskEngineChecks.java) |
| 6 · 入站请求接收 | 中继先接收、校验正文，再占用账号和设备的上游转发名额。服务设置有限的 HTTP 请求接收时间（默认 10 秒，实际关闭有计时器粒度）。单请求回归使用正常 POST、受控延迟读取，再发送正常 GET 并确认返回 200。[时限测试](../tests/ReceiveDeadlineChecks.java) · [转发名额管理](../src/main/java/bridge/rpc/AccountRelay.java) |
| 后端 CI 触发 | 独立的工作流覆盖桥接源码、Python 客户端、服务启动器、夹具及验证脚本。Ubuntu runner 准备 systemd 用户总线、服务日志和 cgroup v2，运行 Linux 矩阵及单独的 120 秒超时用例。[后端工作流](../.github/workflows/linux-backend.yml) |
| 两种架构的版本、摘要与正式推广 | 双架构安装及升级均验证同一归档摘要。正式签名在这四个作业成功后才读取密钥。相对上次固定摘要的已签索引，拒绝降级，拒绝任一架构同版本换包。空源需显式首次引导。[推广检查](../scripts/release/check-promotion.py) · [私有 HTTPS 回归](../tests/apt_promotion.py) |
| 签名索引过期 | `Valid-Until` 写入签名正文。APT 回归验证客户端拒绝已过期索引；带固定摘要的历史基线可用于到期续签时的版本比较。[索引生成](../scripts/release/make-apt-repo.sh) · [发行测试](../scripts/release/test-apt.sh) |

## 一、优先处理的运行问题

### 1. P2 · 提交收到 HTTP 504 后，再次发送会生成新任务

代理可能在设备已受理 PUT 后才返回 504。主进程提交前已保存原任务，网络层保留 504 状态码；Renderer 只对 0、502、503 进入原 ID 查证流程，其余情况重新开放普通发送。如果首个任务已完成，重复发送可能执行两次、产生两次模型用量；如果第一个还占用设备，新任务也可能收到 429。[处理提交回执的分支](https://github.com/cloudwallker/pipe-rpc-bridge/blob/cf24c8f75151a7e70dc1ae393f6fb3681c01d112/desktop/renderer.js#L164) · [响应状态保留](https://github.com/cloudwallker/pipe-rpc-bridge/blob/cf24c8f75151a7e70dc1ae393f6fb3681c01d112/desktop/relay.cjs#L87)

**夹具观察。** 在两次普通“发送”之间给第一次请求返回 504，观察到两个不同 UUID 的 PUT，查询首个任务进度的 GET 为 0，书签最终指向第二个 UUID。此用例记录了客户端发包，没有把两次请求计成两次真实模型执行。**修复验收。** 回执可能丢失的响应应先恢复原书签并按原 ID 查询；确定需要重提时，仍须使用原 ID、原文。测试应断言该次逻辑操作只生成一个 UUID。

### 2. P2 · 常驻 Pi 退出后，设备仍能执行任务，但新任务入口拿不到实例 ID

空闲设备的 `/state` 委托常驻 Pi 执行 `get_state`。独立启动器仅创建一次这个进程，设备 JVM 和任务进程工厂仍能工作。桌面和 CLI 在普通新建任务前都会先查状态，因此客户端看到设备在列表中，却无法发起工作。[状态查询](https://github.com/cloudwallker/pipe-rpc-bridge/blob/cf24c8f75151a7e70dc1ae393f6fb3681c01d112/src/main/java/bridge/rpc/DeviceEndpoint.java#L80) · [进程创建](https://github.com/cloudwallker/pipe-rpc-bridge/blob/cf24c8f75151a7e70dc1ae393f6fb3681c01d112/src/main/java/bridge/rpc/DeviceEndpoint.java#L170) · [客户端准备任务](https://github.com/cloudwallker/pipe-rpc-bridge/blob/cf24c8f75151a7e70dc1ae393f6fb3681c01d112/desktop/relay.cjs#L101)

**设备接口实测。** 在本地设备和会正常退出的 RPC 夹具中，第一次状态查询是 200，常驻进程退出后是 503。使用先前取得的同一实例 ID 仍能提交新任务，返回 202，最终得到 `succeeded` 及预期文本。中继的状态接口会将该设备 503 映射为 502，这是从转发代码核对的行为。**修复验收。** 将端点实例和状态进程健康分别报告，或受控重建状态进程。常驻 Pi 正常退出后的普通桌面/CLI 新建任务应成功，同时能观察到状态进程异常。[中继映射](https://github.com/cloudwallker/pipe-rpc-bridge/blob/cf24c8f75151a7e70dc1ae393f6fb3681c01d112/src/main/java/bridge/rpc/AccountRelay.java#L198)

### 3. P2 · 启动确认未到时，取消已登记，但尚未送到 Pi

设备向 Pi 发 prompt 后，会阻塞等待启动回执最多 12 秒。接受取消的 HTTP 线程只设置标记。负责读取标记和发送 abort 的循环要等启动回执回来才会进入。[等待启动确认](https://github.com/cloudwallker/pipe-rpc-bridge/blob/cf24c8f75151a7e70dc1ae393f6fb3681c01d112/src/main/java/bridge/rpc/DeviceTasks.java#L228) · [处理取消标记](https://github.com/cloudwallker/pipe-rpc-bridge/blob/cf24c8f75151a7e70dc1ae393f6fb3681c01d112/src/main/java/bridge/rpc/DeviceTasks.java#L248)

**设备接口实测。** 让本地 RPC 夹具延迟约 3 秒确认启动。设备立即回复 `200/queued`；约 2.99 秒后才收到 abort，最终为 `cancelled`。让夹具始终不发启动确认时，取消仍返回 `200/queued`，约 11.99 秒后任务变为 `unknown/task_timeout`，对端没有收到 abort。**修复验收。** 把取消纳入等待启动回执的控制流程，区分“已登记”“已派发”“已结算”。应分别验证延迟、丢失和晚到的回执，以及取消后对端已开始执行的情形。

### 4. P2 · 设备忙时提交第二份任务，会打断第一份的观察

观察任务 A 时提交 B，主进程先把当前任务设为 B。若 A 此时轮询，主进程会因标识不匹配返回 404，Renderer 停止观察并禁用取消。随后设备以 429 拒绝 B，主进程恢复 A 的书签，界面仍处于暂停状态。[提交与回滚](https://github.com/cloudwallker/pipe-rpc-bridge/blob/cf24c8f75151a7e70dc1ae393f6fb3681c01d112/desktop/main.cjs#L39) · [停止观察的分支](https://github.com/cloudwallker/pipe-rpc-bridge/blob/cf24c8f75151a7e70dc1ae393f6fb3681c01d112/desktop/renderer.js#L117)

**夹具观察。** 延迟 B 的 429，让 A 的轮询先到，实际书签回到 A，“继续查看”可见，“取消任务”禁用。**修复验收。** 分开保存正在提交的任务和正在显示的任务，或在提交期间有序暂停、恢复旧观察。B 返回 429 后，A 应自动续读并保有可用的取消操作。

### 5. P2 · 最后一页书签写盘失败，重试能看到结果但不会补写游标

Renderer 先更新内存中的 `after`，再请求主进程写书签。写盘失败后若点击“继续查看”，下一次轮询已从新游标开始；返回空终页时不会再次写入，结果却照常显示。[推进游标和写入](https://github.com/cloudwallker/pipe-rpc-bridge/blob/cf24c8f75151a7e70dc1ae393f6fb3681c01d112/desktop/renderer.js#L89)

**夹具观察。** 仅让最后一页第一次书签写入返回磁盘空间不足。事件请求的游标依次为 0、1，写新游标尝试 1 次，读取结果 1 次，磁盘中的游标仍是 0。重开将重读旧页。**修复验收。** 分清已呈现与已持久化的游标，在恢复时补写且不重复渲染。重开后的书签应为 1。

### 6. P2 · 客户端上传停滞时，中继的转发名额没有应用层读时限

中继先获取账号和设备名额，再同步读取提交的 HTTP 正文。`readNBytes` 受 16 KiB 大小限制，项目没有为这段请求体读取设置截止时间。中继到设备的 6 秒 HTTP 请求超时在正文读完后才生效。上行连接停滞时，设备名额可能一直被占到连接关闭或外层代理超时。同一设备其他正常请求可能因此收到 429。[取得名额](https://github.com/cloudwallker/pipe-rpc-bridge/blob/cf24c8f75151a7e70dc1ae393f6fb3681c01d112/src/main/java/bridge/rpc/AccountRelay.java#L117) · [读取请求体](https://github.com/cloudwallker/pipe-rpc-bridge/blob/cf24c8f75151a7e70dc1ae393f6fb3681c01d112/src/main/java/bridge/rpc/TaskHttp.java#L124)

**证据与验收。** 此项为静态复查，影响持续时间取决于实际 HTTP 服务、代理和连接配置。应建立入站请求体的读时限，确保超时能释放名额。在正常客户端中途失去网络后，下一次合法请求应能在约定时限内被处理。

## 二、发行和持续集成缺口

| 项目 | 可核对的现状 | 建议验收条件 |
| --- | --- | --- |
| P2 · 后端入口改动可能绕过持续集成 | 唯一工作流的路径过滤包含 Java、桌面、tests 和发行脚本，但遗漏 `scripts/run-session.sh`、`scripts/pi-task.py`、`scripts/verify-all.sh`、`verify.sh`、`worker.py`。而且该工作流未运行完整 Linux 行为矩阵。[触发条件](https://github.com/cloudwallker/pipe-rpc-bridge/blob/cf24c8f75151a7e70dc1ae393f6fb3681c01d112/.github/workflows/linux-desktop.yml#L5) · [完整矩阵](https://github.com/cloudwallker/pipe-rpc-bridge/blob/cf24c8f75151a7e70dc1ae393f6fb3681c01d112/scripts/verify-all.sh#L18) | 增加覆盖这些路径的后端作业，普通机器验证协议与账号隔离，在支持 systemd 和 cgroup 的环境验证进程树。 |
| P2 · 正式签名可重复使用相同版本号发行不同内容 | 测试模式只与固定 0.1.0 基线比较版本；正式模式不检查上一次发布的版本或摘要。相同版本的不同包字节可能进入新快照，已经安装该版本的用户不会经普通的 APT upgrade 自动取得变更。[版本比较](https://github.com/cloudwallker/pipe-rpc-bridge/blob/cf24c8f75151a7e70dc1ae393f6fb3681c01d112/.github/workflows/linux-desktop.yml#L164) | 对照上次正式快照逐架构比较。内容变化要求版本递增，同一版本只允许重用相同字节。 |
| P2 · 正式签名工件与升级验收缺少关联 | `release` 跳过私有 HTTPS 正反例和双架构在途升级；签名工件在 archive 作业上传，新装作业在其后。流程未将正式包摘要与已通过升级的候选记录绑定。[工件上传](https://github.com/cloudwallker/pipe-rpc-bridge/blob/cf24c8f75151a7e70dc1ae393f6fb3681c01d112/.github/workflows/linux-desktop.yml#L207) · [升级作业条件](https://github.com/cloudwallker/pipe-rpc-bridge/blob/cf24c8f75151a7e70dc1ae393f6fb3681c01d112/.github/workflows/linux-desktop.yml#L291) | 长期发布前记录同一组 DEB 摘要及两架构安装、升级证据，全部通过后才向稳定源推广。当前私有测试源已完成约定验收。 |
| 长期源的时效策略 · 元数据缺少 `Valid-Until` | 生成脚本设置 `Date`，没有指定已签索引的到期字段。在留存的两个签名快照里均确认没有 `Valid-Until`。临时密钥的到期时间和工件保留天数控制的是不同对象。[Release 生成](https://github.com/cloudwallker/pipe-rpc-bridge/blob/cf24c8f75151a7e70dc1ae393f6fb3681c01d112/scripts/release/make-apt-repo.sh#L42) | 建立长期源时按更新周期设置索引有效期，检验正常刷新、过期拒绝和重新签发。测试源可按其一次性用途管理。[Debian 源配置](https://manpages.debian.org/bookworm/apt/sources.list.5.en.html) |

## 三、哪些场景实际跑过

| 层次和入口 | 环境与本轮观察 |
| --- | --- |
| 桌面协议单测 · `node --test desktop/test/relay.test.cjs` | 6/6 通过，覆盖账号切换、凭据及 origin 校验、书签隔离、事件游标、原 ID 重试和 HTTP 状态处理。[测试源码](../desktop/test/relay.test.cjs) |
| 双账号端到端 · `python3 tests/desktop_pi.py "$pi_bin"` | WSL，真实 Java 中继、两个设备和两个真实 Pi 1.6.1 运行本地确定性模型，控制端使用实际桌面网络客户端。两账号同时使用相同任务 UUID，各自收到本账号的标记和完整答案 42、274。另一用例取消一方，另一方的进度和答案正常。两个断言组通过。[测试入口](../tests/desktop_pi.py) · [客户端断言](../tests/desktop-pi.cjs) |
| Linux 后端 · `bash scripts/verify-all.sh "$pi_bin"` 及 `python3 tests/task_engine_checks.py --deadline` | WSL，11 个分组得到 82 条 PASS，含同一会话 8 个请求、工具收据、双账号隔离、独立网络命名空间、TLS 和 JVM 正常退出/SIGTERM/SIGKILL 的整树回收。单独的 120 秒时限用例得到 `unknown`，确认子进程被回收。两次退出码均为 0，合计 83 条 PASS，与仓库逐项输出逐行、顺序一致。[矩阵入口](../scripts/verify-all.sh) · [逐项输出](test-output.txt) |
| 桌面故障夹具 · 上述第 1、4、5 项 | Node 24.15.0。执行实际 Renderer、主进程 IPC 处理函数、请求客户端和书签文件读写，通过受控 DOM、Electron 外壳、时钟和 HTTP 响应注入三种时序，三项均观察到该版缺陷。图形窗口和真实 Pi 的证据来自单独的集成检查。 |
| 生命周期夹具 · 上述第 2、3 项 | WSL 下重编当前 Java。通过设备回环 HTTP 接口及可延迟回执的本地 RPC 子进程，观察状态进程自然退出、回执延迟、回执缺失三种时序，全部与报告相符。 |
| 私有 APT 工件复核 | 对留存的 0.1.0、0.1.1 两份测试快照分别使用其公钥验证签名，沿 `Release → Packages/Packages.gz → DEB` 核对了四份包的大小与摘要。两份本地快照的临时密钥不同。0.1.1 的主程序、`chrome-sandbox`、`chrome_crashpad_handler` 和 `libffmpeg.so` 的 ELF 头共 8/8 与 amd64 或 arm64 一致。 |
| 原生 Linux 桌面安装、同时运行和升级 · 既有 CI | 本轮重新读取作业状态，7/7 成功。两个原生 Ubuntu 24.04 runner 各做新装和从 0.1.0 到 0.1.1 的真实升级。每台 runner 中 A 的新版窗口续读取得 42，B 的原进程取得 274，模型各执行一次。同一密钥下的升级证据来自该次 CI 成对生成的基线与候选。该次提交与复查版本间仅有两份文档变化。[AMD64 升级作业](https://github.com/cloudwallker/pipe-rpc-bridge/actions/runs/46230816246/job/141246959808) · [ARM64 升级作业](https://github.com/cloudwallker/pipe-rpc-bridge/actions/runs/46230816246/job/141246959819) |

**本次覆盖的边界。** 两个账号、两个设备服务和不同网络命名空间均有实测。双架构的原生运行证据来自 CI；没有对两台位于不同物理网络的用户电脑做现场联测。本地模型用于确定性比对，外部模型供应商的网络、配额、账单行为不在这些断言内。私有 HTTPS 工装为切换快照会移除条件请求头，真实 CDN 缓存和长期生产软件源尚待单独验收。[HTTPS 测试工装](../tests/apt_https.py) · [升级记录](desktop-upgrade.zh-CN.md)
