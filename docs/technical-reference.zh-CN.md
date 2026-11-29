# Pipe RPC Bridge 技术手册

这套系统让一个账号给自己名下的 Linux 电脑发送文本任务、查看 Pi 正在输出的文字、取回最终答案。运行 Pi 的是设备，发起操作的是 Electron 桌面端或 Python 命令行，中间由 Java 服务校验归属、转发请求。只想先跑通一遍，可从第 2 节开始。维护后端看第 3–6 节，准备分发 Linux 包看第 7–8 节。

本文对应桌面端 **0.1.3** 和 Pi **1.6.1**。[代码复查与修复记录](code-review-2026-11-29.zh-CN.md)保留了旧版的故障时序和修复版的回归结果。

## 1. 一份任务经过哪些进程

以账号 A 给书房电脑发任务为例。桌面端先拿到书房电脑这次启动的实例标识，再生成任务 UUID。中继从自己的登记表中查出这台电脑的地址和设备凭据。设备接受文本，启动一个新的 Pi 子进程。回复的公开文本和最终答案沿原路径返回。账号 B 同时工作时，即使两个客户端生成了完全相同的任务 UUID，中继和设备也分别核对各自的归属。

```mermaid
flowchart LR
  A["账号 A 的桌面端或 CLI"] --> R["AccountRelay · Java"]
  B["账号 B 的桌面端或 CLI"] --> R
  R -->|"按 A 的绑定转发"| DA["设备 A · DeviceEndpoint"]
  R -->|"按 B 的绑定转发"| DB["设备 B · DeviceEndpoint"]
  DA -->|"stdin / stdout"| PA["设备 A 的任务 Pi"]
  DB -->|"stdin / stdout"| PB["设备 B 的任务 Pi"]
```

| 位置 | 实际职责 | 阅读入口 |
| --- | --- | --- |
| 控制电脑 | Renderer 显示进度。Preload 暴露有限的 IPC 操作，主进程校验调用窗口、保管已连接账号、请求中继并保存任务书签。 | [桌面主进程](../desktop/main.cjs)、[请求客户端](../desktop/relay.cjs)、[界面逻辑](../desktop/renderer.js) |
| 账号中继 | 校验账号凭据，按绑定选设备和上游地址，限制并发。向设备使用独立设备凭据，收到答案后复核归属并挑选公开字段。 | [AccountRelay](../src/main/java/bridge/rpc/AccountRelay.java)、[TaskHttp](../src/main/java/bridge/rpc/TaskHttp.java) |
| Linux 设备 | 常驻 JVM 管 HTTP。一个常驻 Pi 支持空闲状态查询，另为每份文本任务启动独立 Pi。任务进度与结果暂存在此 JVM 内。 | [DeviceEndpoint](../src/main/java/bridge/rpc/DeviceEndpoint.java)、[DeviceTasks](../src/main/java/bridge/rpc/DeviceTasks.java) |
| Pi 运行时 | 本项目对接上游 TypeScript/Node.js 的 Pi coding agent。Java 用子进程的标准输入输出与它交换 RPC 消息。模型配置、供应商凭据由执行设备管理。Python 另用于 CLI 和测试。 | [上游程序清单](https://github.com/earendil-works/pi/blob/v1.6.1/packages/coding-agent/package.json)、[RPC 协议](https://github.com/earendil-works/pi/blob/v1.6.1/packages/coding-agent/docs/rpc.md) |

任务正文、公开进度和答案会经过中继。选择在线模型时，设备还会把正文交给相应供应商。独立设备的远程文本入口以固定参数启动 Pi，包括 `--no-session`、`--no-tools`、`--no-mcp` 和 `--no-extensions`。仓库另有嵌入式工具跟踪入口，详见第 5 节。

## 2. 从源码跑通一次

**准备环境。** 中继和设备需要 JDK 17+、Bash、curl、GNU coreutils。首次构建下载并核对 Jackson JAR 的 SHA-256，以 Java 17 为编译目标。执行设备另需绝对路径可访问的 Pi 1.6.1、兼容的 Node，以及该设备服务用户可用的文本模型配置。桌面源码开发使用 Node 24。完整进程树监督需要 Linux、systemd 254+ 用户管理器和 cgroup v2。[构建脚本](../build.sh) · [部署与注册表示例](remote-control.zh-CN.md)

1. 在中继和设备的仓库目录分别运行 `bash build.sh`。在设备服务环境中注入 `PI_DEVICE_CREDENTIAL`，它应与中继登记给该设备的凭据一致。将 Pi 的配置目录按需放入 `PI_CODING_AGENT_DIR`。先以同一 Linux 用户确认 Pi 可启动并可用所选模型。
2. 在设备终端运行 `bash scripts/run-session.sh --device desk 9011 "$(command -v pi)"`。该命令在前台等待服务，启动时输出 systemd 单元名。在中继和设备共用主机的例子中，登记的设备根地址是 `http://127.0.0.1:9011`。
3. 在中继按[注册表示例](remote-control.zh-CN.md)建立 `bindings.json`，填入账号 ID、设备 ID、所有者、设备地址及相应的环境变量名，并将实际值注入中继进程。账号凭据与设备凭据各自唯一。在第三个终端连接服务前，先启动中继和设备。
4. 在控制端把账号凭据注入 `PI_ACCOUNT_CREDENTIAL`，运行下列客户端命令。进度和三个定位字段输出到 stderr，最终文本单独输出到 stdout。改用桌面端时，在 `desktop/` 运行 `npm ci`、`npm test`、`npm start`，输入中继根地址与账号凭据，选设备后发送同一段文字。

```bash
# 在中继终端执行
java -cp 'target/classes:target/lib/*' bridge.rpc.AccountRelay bindings.json 9000

# 在控制端的仓库根目录执行
printf '%s' '把“例会延到下午三点，地点不变”改写成一句通知。' |
  python3 scripts/pi-task.py --device desk run > answer.txt
cat answer.txt
```

Java 服务都只监听 IPv4 回环地址。位于不同电脑时，两个方向都要可达：桌面端能访问中继，以及中继能访问目标设备。配置 HTTPS 反向代理或把每台设备映射到不同的受控隧道端口。HTTPS 使用有效主机名和可信证书链，设备入口使用私有 CA 时要向中继 JVM 配置信任。系统依靠预配绑定；设备发现、账户注册和 NAT 穿透需要部署侧提供。更新关系或撤销账号后重新加载配置的方式是重启中继。[设备部署与轮换](remote-control.zh-CN.md)

### 在同一工作目录重复构建

同一台开发机可能一边运行设备服务，一边被两组测试调用 `bash build.sh`。每个构建在 `target/` 下创建自己的暂存目录，先校验下载的 JAR，再把完整文件移到 `target/lib/`。编译器向私有目录输出，`javac` 成功后才按文件原子替换 `target/classes/` 中的 class。已有的真实目录及 `target/classes:target/lib/*` 类路径仍可使用。编译报错时，前一份 class 可继续加载。[构建入口](../build.sh) · [并行构建用例](../tests/build_concurrency.py)

首次构建要等脚本成功退出后再启动 JVM。逐文件替换适用于同一份源码的并行构建；部署互不兼容的新旧版本时，给两版各用独立目录和 JVM，以免一个进程延迟加载到另一版的类。

## 3. 任务身份、接口与续读

同一任务需同时定位到账号、设备、设备实例 `session` 和任务 UUID。`session` 是设备 JVM 端点的启动代次。单个 Pi 进程里用于匹配请求和响应的 RPC `id` 生命周期更短，不能用来找回远程任务。工具的 `toolCallId` 则跟踪某个工具调用。

先用账号 Bearer 凭据调用 `GET /v1/devices`，在返回列表中选设备，再读 `GET /v1/devices/{device}/state` 的 `session`。客户端生成小写标准 UUID。下表中 `T` 表示 `/v1/devices/{device}/sessions/{session}/tasks/{task}`。[协议实现](../src/main/java/bridge/rpc/TaskHttp.java) · [命令行客户端](../scripts/pi-task.py)

| 操作 | 方法与正文 | 如何判断下一步 |
| --- | --- | --- |
| 发送 | `PUT T`，JSON 仅含 `{"prompt":"待处理文本"}` | 202 表示设备已受理。响应丢失时先用原标识读取；同一 ID 和逐字相同的原文可重试，同一 ID 换原文会得到 409。 |
| 看过程 | `GET T/events?after=0` | 每页从上个游标之后返回。显示本页后保存 `next`，`more=true` 时继续取页；暂时无新内容时短暂停顿再查。 |
| 拿结果 | `GET T/result` | `succeeded` 从 `text` 取完整答案；`failed`、`unknown` 读 `error`。始终核对返回的设备、实例、任务 ID。 |
| 取消 | `POST T/cancel`，空正文 | 200 返回当前快照。继续取事件和结果，直到终态。已结束时再次取消会返回原状态。 |

例如，客户端已看到第 5 条事件后断网。恢复后以 `after=5` 请求，显示 `seq=6` 起的事件；同页即使已显示终态，也要取完 `more` 指示的后续页。设备只保留最近 128 条，每页至多 16 条。若最早可读的序号已经是 12，`lost=true` 表示 6–11 已过期；界面应提示缺口，最终文本仍可在记录保留期内单独获取。完整答案来自助手消息，不能只靠拼接仍可见的片段恢复。

```bash
# 使用首次提交时输出的 session 和 task
python3 scripts/pi-task.py --device desk watch "$session" "$task" --after 5
python3 scripts/pi-task.py --device desk cancel "$session" "$task"
```

设备接受请求时记为 `queued`；Pi 确认 prompt 已启动后记为 `running`。进度从助手的公开 `text_delta` 取得；设备读取最后一次助手消息的结束原因和文本，结合 `agent_settled` 认定终态。模型报错可记为 `failed/model_error`，收到中止结算可记为 `cancelled`。派发后失去 Pi 连接或等不到结算时可能是 `unknown`。这时无法从缺失的回执推断执行是否完成。[任务引擎](../src/main/java/bridge/rpc/DeviceTasks.java)

## 4. 三层并发与账号隔离

| 层 | 上限与行为 | 该观察什么 |
| --- | --- | --- |
| 账号中继 | 每个账号最多 4 个同时转发的 HTTP 请求；每设备最多 2 个。令牌在单次转发结束时释放。 | 大量频繁轮询也会占名额。429 时退避；另一账号有独立额度。 |
| 设备任务 | 每设备同时执行 1 份。原 ID、原文的重试可取得已有记录；不同设备各自可运行。 | 业务忙和短时转发限流都可能得到 429。检查设备上已有任务再发新 UUID。 |
| Pi RPC | 一个会话最多 32 个在途请求，读写由专用线程负责。响应凭 ID 和命令名匹配，异步事件另行排队。 | 8 个线程可在一个 Pi 上并发查询；慢读端造成背压，超出上限会显式失败。 |

中继先鉴权、核对设备归属，收到并验证任务正文后才申请转发名额。两个 Java 服务在创建 HTTP 服务器前设置 OpenJDK 入站请求接收时限，默认 10 秒；请求体未读完也会在计时器触发时关闭连接。这个时限与中继请求上游的超时、单份 Pi 任务的执行时限各自计时。把服务嵌入已创建 HTTP 服务器的 JVM 时，需在 JVM 启动时配置 `-Dsun.net.httpserver.maxReqTime=10`，因为默认实现会缓存该属性。[接收与转发顺序](../src/main/java/bridge/rpc/AccountRelay.java) · [OpenJDK 21 时限实现](https://github.com/openjdk/jdk21u/blob/master/src/jdk.httpserver/share/classes/sun/net/httpserver/ServerImpl.java)

中继按认证结果选择设备。设备以 `(owner, task)` 在当前实例查记录，返回时中继检查 `owner/device/session/task` 并重新构造允许的字段。客户端再核对可见标识。将 A 的任务 UUID 复制到 B 的请求中，本身既不会选中 A 的设备，也不能取出 A 的正文。测试同时核对两个方向的文本、结束答案、真实模型调用次数和取消后的另一账号。[中继源码](../src/main/java/bridge/rpc/AccountRelay.java) · [双账号验收](../tests/task_checks.py)

**保留和容量。** 请求正文最大 16 KiB，prompt 最多 2048 个 UTF-16 代码单元，部分表情占两个单元。远程文本不能以 `/` 或 `!` 开头。输出上限 8192 个代码单元。每实例保留最近 32 份记录，还记住最多 4096 个已用的账号与 ID 组合；被淘汰的任务返回 410，已用集合满后不再接受新 ID。设备重启生成新的 `session`，此前的结果会丢失。需要归档时应在有效期内将最终结果导出。[限额实现](../src/main/java/bridge/rpc/DeviceTasks.java)

## 5. Linux 管道、取消和整树退出

### 管道读写与事件队列

Java 的 `ProcessBuilder` 启动 Pi，并要求三条独立管道。一个线程将命令编码为 UTF-8、按 LF 分帧写入 stdin；第二个线程从 stdout 解析响应和异步事件；第三个线程持续排空 stderr。子进程的 stderr 若写满，即使 stdout 的协议正确，子进程也可能阻塞。合并 stderr 和 stdout 又会让诊断文字被当成 RPC 帧。每帧最多 256 Ki 个 Java 字符。格式错误、截断帧或异常响应 ID 会使会话失败，并通知等待中的调用方。[PiRpcSession](../src/main/java/bridge/rpc/PiRpcSession.java) · [上游 RPC](https://github.com/earendil-works/pi/blob/v1.6.1/packages/coding-agent/docs/rpc.md)

要区分两个缓冲区。Java 与单个 Pi 之间的原始事件队列满 128 条后，会话显式失败。设备给远程观察者保留的公开事件窗口滚动淘汰旧项，由 `lost` 指出缺口；设备仍可能成功完成任务。关闭客户端只停止观察。任务执行时限为 120 秒，通常最多等 12 秒取得 prompt 启动确认。等确认期间收到取消，设备会及时派发一次 abort。即使启动确认丢失，Pi 已发出的取消结算仍能确认终态；未取得结算时，abort 后最多再等 5 秒，且受剩余任务时间约束。[会话并发测试](../tests/SessionChecks.java) · [任务生命周期回归](../tests/TaskEngineChecks.java)

### 工具取消与断线

嵌入带工具的 Pi 时，宿主消费事件，按 `toolCallId` 关联启动和结束。测试工具写入一份本地收据。写前取消可得到 0 份，写后取消仍有 1 份。只看到启动就断线，应标记 `UNKNOWN`；已经收到结束事件，则保留工具报告的结果。处理这种情况需核对业务收据或自己的幂等记录，不能仅根据“连接已断”重新执行有副作用的操作。[九种工具时序及观察](tool-execution.zh-CN.md)

### JVM 退出与进程树回收

直接关闭 Java 会话时，代码终止并等待直接子进程。要在 JVM 自身收到 SIGKILL 后仍清理孙进程，使用仓库的监督启动器。它为每次服务建立独立 systemd 用户单元，设 `ExitType=main`、`KillMode=control-group`、`TimeoutStopSec=2s`、`SendSIGKILL=yes`。JVM 无法执行关闭钩子时，由服务管理器清理该 cgroup 内的其余进程。用启动时打印的单元名检查日志和状态；测试会同时核对进程身份和另一服务的存活。[启动器](../scripts/run-session.sh) · [树回收用例](../tests/tree_checks.py) · [systemd.kill](https://www.freedesktop.org/software/systemd/man/latest/systemd.kill.html)

## 6. 桌面端的恢复边界

登录页可离线查阅安装包附带的手册，选题并复制原文和问题。连接账号后，在任务表单预览同一份正文，选定设备并发送。窗口只向主进程索取预设的[手册主题](project-topics.json)，正文来自随包的技术手册。切换账号会清空当前草稿。[桌面用法](desktop.zh-CN.md)

书签键由中继 origin 与账号凭据共同派生。每个键保存最近一份任务的设备、实例、任务 ID 和确认的游标，总共保留最多 64 个键。磁盘书签不保存凭据、原文、已显示的文本和最终答案。关闭后在同一用户目录、使用原凭据重新连接，可从书签位置续看同一任务并单独取完整结果。重新输入凭据、设备服务持续运行、记录仍在保留期，是升级后恢复的三个条件。凭据轮换会改变书签键。[书签实现](../desktop/bookmarks.cjs) · [升级验收](desktop-upgrade.zh-CN.md)

账号切换时中止旧请求。桌面主进程检验 IPC 消息来自预期窗口、主框架和本地页面，Renderer 启用了沙箱和上下文隔离。提交遇到连接中断、HTTP 408 或 5xx 时，界面保留原任务 ID 和原文，先查询设备。另一份提交等待确认时，原任务仍可观察和取消。已显示的事件页若未能写入书签，点击“继续查看”会补写该页，然后续读或显示最终结果。[桌面实现](../desktop/main.cjs) · [打包窗口回归](../tests/desktop-ui.cjs)

控制端在读取事件时断线，设备仍可执行已经接收的任务。保留最后成功读取的游标，使用同一中继和账号重新连接，按原设备、实例和任务 ID 读取后续事件，然后再取最终结果。若响应页丢失，游标仍指向上一页；若设备返回 `lost`，说明部分历史进度已过保留窗口，应单独查询终态。验收时让两个账号同时提交相同 UUID，在 Java 已响应 A 的事件请求后切断 A 的 TCP 回程。B 在这段时间内收到 274，A 恢复后拼回完整文本并收到 42。两份模型调用记录各有自己的输入一次。[双账号断线用例](../tests/desktop-pi.cjs) · [验证条件与结果](validation.zh-CN.md)

## 7. Electron 如何分发 x64 和 arm64 预编译包

一个发布版本有三层对象：Electron 项目提供对应 CPU 的运行时，应用打包器把运行时和 `app.asar` 等资源组装成 DEB，APT 发布者再为两份 DEB 生成签名索引。JVM、Pi 和模型配置装在执行设备上；本项目的桌面 DEB 只交付控制端。

| 层面 | Intel / AMD 64 位 | ARM 64 位 |
| --- | --- | --- |
| Node / Electron 的架构名 | `x64` | `arm64` |
| Linux 内核架构 | `x86_64` | `aarch64` |
| Debian 包架构 | `amd64` | `arm64` |
| 当前版本的 DEB | `pipe-rpc-desktop_0.1.3_amd64.deb` | `pipe-rpc-desktop_0.1.3_arm64.deb` |

项目锁定 Electron 45.3.2、electron-builder 26.15.3。两个原生 Ubuntu 24.04 runner 分别检出同一提交，校验 `process.arch`、`dpkg --print-architecture`，各自 `npm ci`、测试和打包。工作流使用系统 FPM 1.17.0 并设置 `USE_SYSTEM_FPM=true`。对应架构在各自宿主执行下列打包命令。[依赖和 DEB 配置](../desktop/package.json) · [实际工作流](../.github/workflows/linux-desktop.yml)

```bash
# 从 desktop/ 执行，在每台宿主上分别设置 arch=x64 或 arch=arm64
npm ci
npm test
USE_SYSTEM_FPM=true npm exec -- electron-builder --linux deb "--$arch" --publish never
dpkg-deb -f dist/*.deb Package Version Architecture Depends
sha256sum dist/*.deb
```

**哪些依赖真正需要分架构？** 本项目没有声明业务用的原生 Node 插件。当前必须匹配 CPU 的是 Electron/Chromium 可执行文件和随包库，目标系统另需满足 DEB 的 `Depends`，例如 GTK 3、NSS、GBM、AT-SPI 和 ALSA。JS/HTML/CSS 随应用归档。以后添加 `.node` 插件时，要同时检查 CPU、libc、Node-API 或 Electron ABI 以及共享库；无兼容预编译件才需要针对目标重编。验收时在安装后的应用中实际调用该插件。CI 已检查主 ELF 的 `Machine` 并在 Xvfb 启动真实窗口，覆盖的是当前依赖集和 Ubuntu 24.04。[Electron 原生模块指南](https://www.electronjs.org/docs/latest/tutorial/using-native-node-modules) · [平台依赖和排错示例](electron-linux.zh-CN.md)

## 8. Linux 包的签名、安装与升级

本项目签的是 **APT 仓库的 Release 元数据**。客户机先用该源专属的 `Signed-By` 公钥验证 `InRelease`，再用其中的摘要核对 `Packages`，最后按包索引核对下载 DEB 的 SHA-256 和大小。HTTPS 另行验证服务器证书与主机名。校验一个从同处下载的裸 SHA-256 只能判断文件内容是否相符，发布者身份要从已经建立的签名信任链得到。[Debian apt-secure](https://manpages.debian.org/stable/apt/apt-secure.8.en.html)

1. **组装。** 两个架构的 DEB 必须包名、版本相同。脚本在临时目录生成 `pool/main/{arch}/` 和 `dists/stable/main/binary-{arch}/Packages[.gz]`，汇总为 `Release`。[生成脚本](../scripts/release/make-apt-repo.sh)
2. **签名与推广。** 脚本根据完整主密钥指纹导出公钥，用 GnuPG 生成内联签名 `InRelease`，再用 `gpgv` 自验。CI 测试索引包含 2 天有效期。手动从 main 选择 `release` 后，也须先用同一测试归档通过双架构新装和升级，再用原 DEB 生成正式签名工件。推广前核对上次已部署索引的固定摘要、签名、版本和分架构包摘要。正式索引的有效期默认 30 天。[发行环境与首次建源](desktop.zh-CN.md)
3. **客户端验收。** 独立渠道确认发布者的完整指纹，把相应公钥放入该源专用 keyring，源定义通过 `Signed-By` 引用它。私有测试链分别改变 CA、主机名、仓库公钥，验证三种错误均被拒绝。安装作业另从签名的本地文件源新装；升级作业在测试机上使用同一 HTTPS 地址切换签名快照。[APT 检验](../scripts/release/check-apt.py) · [HTTPS 用例](../tests/apt_https.py)
4. **在途升级。** 私有测试先生成 0.1.2 快照，再签 0.1.3，检查新版已签 `Date` 严格递增。两个原生架构都先装旧包，A、B 两个窗口各自跑 Pi 任务。关闭 A，执行实际 APT 升级，B 保持原进程运行。用新版重开 A 并输入原凭据，核对原任务 ID、游标和完整答案，再卸载。若 `apt-get update` 成功而候选仍旧，查看 `apt-cache policy pipe-rpc-desktop`、是否重新下载 `Packages`、两次签名的 `Date`。[升级验收与排错](desktop-upgrade.zh-CN.md)

用私有临时源可验收签名链、索引有效期、新装和在途升级。真实发行密钥的保管、实际部署以及用户安装时信任的公钥，需在目标发行环境验证。[代码复查与修复记录](code-review-2026-11-29.zh-CN.md) · [双架构工作流](../.github/workflows/linux-desktop.yml)

## 9. 值班时先判断哪一段出问题

| 观察 | 先做什么 |
| --- | --- |
| 收到 401，或已连接却看不到目标 | 401 先核对使用的是该中继的账号凭据。设备列表为空或跨账号请求得到 404 时，核对注册表 owner 和设备 ID，以及中继是否已重启载入。 |
| 设备在列表里，状态探针异常 | 独立设备上的常驻 Pi 退出时，`/state` 返回 200、原实例 ID、任务引擎的忙闲状态和 `stateProbeUnavailable:true`；仍可提交新任务。若请求本身收到 502/503，另外检查中继到设备的网络、证书和设备服务。在重启端点前保存仍可读取的结果。 |
| 刚提交就断线或出现 504 | 0.1.2 会先查询原任务，回执未确认期间锁住普通发送。若设备暂时找不到任务，可继续查询或显式使用原 ID 和原文重提。CLI 用首次输出的标识续查。 |
| 忙时新任务被拒 | 429 时等待设备释放。原任务应持续刷新并可取消；重试新任务前先确认上一份的终态。 |
| 进度有缺口或重开后少了先前文字 | 查看 `lost`、`first` 和书签游标。重开后按保存点续读，完成时取 `result.text`。本地书签写失败时，先记录原 ID，必要时从已知游标用 CLI 核对。 |
| 出现 409、410 或 unknown | 409 先查设备实例和原提交正文；410 表示记录已淘汰；`unknown` 表示结果未确认。保留原标识和错误码再判断后续操作。 |
| 装包后启动失败 | 依次核对 DEB 架构、安装后主程序的 ELF Machine、系统库、普通用户及图形会话。若进入界面后才失败，再排查中继连接。 |

## 10. 如何复跑验证

下列命令在仓库根目录执行。完整 Linux 矩阵要求前述 Linux 工具与 systemd 用户会话；独立网络命名空间用例还需要可用的 unprivileged user/net namespaces 和 iproute2。矩阵会显式报告相应跳过情况。夹具启动真实 Pi 进程，但按本地固定模型产生可比对的文本，无需外部模型账号。

```bash
pi_bin=$(command -v pi)
node --test desktop/test/relay.test.cjs
bash scripts/verify-all.sh "$pi_bin"
python3 tests/task_engine_checks.py --deadline
```

只复查这两项时，先用 `bash build.sh` 准备已校验的依赖，然后分别运行 `python3 tests/build_concurrency.py` 与 `python3 tests/desktop_pi.py "$pi_bin"`。前者在临时目录编译同一份源码，后者运行桌面网络客户端、真实 Java 中继及两套 Pi 设备进程。安装后的 Electron 窗口和包升级由独立的双架构作业验证。[本次实测和复查](code-review-2026-11-29.zh-CN.md) · [逐项 Linux 验证记录](validation.zh-CN.md) · [桌面端实测](desktop.zh-CN.md) · [双架构在途升级](desktop-upgrade.zh-CN.md)
