# Pipe RPC Bridge 中文指南

Pi 是处理命令的子进程，Java 客户端通过 Linux 管道与它交换 JSONL 消息。下面从一次状态查询开始，再沿同一条链路检查并发回复、工具取消或断线，以及 JVM 退出后的进程回收。账号和设备的部署步骤见[远程控制指南](remote-control.zh-CN.md)，测试结果见[验证记录](validation.zh-CN.md)。

## 构建和验证

在仓库根目录运行。需要 JDK 17 或更新版本、Bash、GNU coreutils、`curl` 和 Python 3.7 或更新版本。构建脚本从 Maven Central 下载指定版本的 Jackson，核对 SHA-256，再用 `javac --release 17` 编译。产物写入 `target/classes` 和 `target/lib`。

```bash
java -version
javac -version
python3 --version
bash build.sh

java -cp 'target/classes:target/lib/*' bridge.rpc.PipeRpcBridge --fixture normal
bash verify.sh
```

正常运行会打印子进程 PID。随后输出 `get_state OK, isStreaming=false`、`get_messages OK, messages=0` 和 `child exit=0, stderr bytes=0`。`verify.sh` 有 20 个子进程场景和 3 项入口检查，核对退出码、关键输出以及直接子进程是否已退出。需要额外验证同一会话并发时，运行 `python3 tests/session_checks.py`。需要比较两个账号名下的设备时，再运行 `python3 tests/remote_checks.py`。

### 接入 Pi 1.6.1

若已有 `pi` 命令，可用 `pi --version` 确认版本，再执行 `bash verify.sh "$(command -v pi)"`。也可以用 Node.js 22.19 或更新版本把指定版本装到临时目录。 [Pi 1.6.1 的包配置](https://github.com/earendil-works/pi/blob/v1.6.1/packages/coding-agent/package.json)

```bash
(
  set -e
  pi_install=$(mktemp -d)
  trap 'rm -rf -- "$pi_install"' EXIT
  npm install --prefix "$pi_install" --ignore-scripts @earendil-works/pi-coding-agent@1.6.1
  pi_bin="$pi_install/node_modules/.bin/pi"
  "$pi_bin" --version
  bash verify.sh "$pi_bin"
  python3 tests/session_checks.py "$pi_bin"
  python3 tests/tool_checks.py "$pi_bin"
  python3 tests/remote_checks.py "$pi_bin"
)
```

`verify.sh` 的真实 Pi 检查会得到 `PASS real-pi`。这个入口使用临时配置目录、RPC 模式、`--offline` 和 `--no-session`，关闭工具、MCP 和扩展，查询空闲状态和消息列表。同会话测试还核对多个调用方拿到的会话 ID。工具测试有独立入口，它显式加载一个离线模型和一个能写收据的测试工具。[Pi 1.6.1 CLI 参数](https://github.com/earendil-works/pi/blob/v1.6.1/packages/coding-agent/docs/cli.md) · [工具执行与断线](tool-execution.zh-CN.md)

## Linux 管道与文件描述符

Linux 进程通常把文件描述符 `0` 用作 stdin、`1` 用作 stdout、`2` 用作 stderr。Shell 的 `|` 将左侧命令的 stdout 接到右侧命令的 stdin。下面的命令输出 `2`。

```bash
printf 'hello\nworld\n' | wc -l
```

匿名管道是单向的字节流。Java 与 Pi 的双向通信由两条管道完成。`Process` 的方法名以 Java 父进程为视角。 [Linux pipe(7)](https://man7.org/linux/man-pages/man7/pipe.7.html) · [JDK 17 Process](https://docs.oracle.com/en/java/javase/17/docs/api/java.base/java/lang/Process.html)

| 子进程端 | Java 父进程端 | 内容 |
| --- | --- | --- |
| stdin `0` | `child.outputWriter(UTF_8)` 写入 | RPC 命令 |
| stdout `1` | 从 `child.getInputStream()` 严格解码 UTF-8 | RPC 响应和事件 |
| stderr `2` | 独立线程读取 `child.getErrorStream()` | 持续消费诊断输出，累计字节数并丢弃正文 |

管道缓冲区的容量有限。写端在缓冲区满时等待，直到读端消耗足够的数据。读端在缓冲区空且仍有写端时等待。所有写端关闭后，读端先读完剩余数据，再看到 EOF。若读端全部关闭，写端会收到 `SIGPIPE` 或得到 `EPIPE`。只等待进程退出可能卡在写满的管道上。提前关闭 stdout 的读端可能打断子进程退出前的最后一次写入。 [Linux pipe(7)](https://man7.org/linux/man-pages/man7/pipe.7.html)

## Pi RPC 的 JSONL 消息

Pi 使用 UTF-8 JSONL。一条响应可能分成多次写入，一次读取也可能返回多个事件加一条响应。Java 写完 JSON 和 LF（`\n`）后调用 `flush()`。读端允许一个 UTF-8 字符横跨多次读取，在 LF 处切出一帧。CRLF 也可解析，JSON 字符串内部的 Unicode 行分隔符会保留。客户端将非法 UTF-8 和 EOF 前未遇到 LF 的半帧分别报告为编码错误和帧截断。 [Pi 1.6.1 RPC 规范](https://github.com/earendil-works/pi/blob/v1.6.1/packages/coding-agent/docs/rpc.md)

以下两条请求通过同一个写线程发送。客户端可以在收到第一条响应前提交第二条。

```jsonl
{"id":"1","type":"get_state"}
{"id":"2","type":"get_messages"}
```

一个空会话的两条响应可以简化成下面的记录。`get_state` 读取运行状态，`get_messages` 返回会话消息数组。这里用反序示例说明，客户端根据 `id` 找到对应请求，再核对 `command`。

```jsonl
{"id":"2","type":"response","command":"get_messages","success":true,"data":{"messages":[]}}
{"id":"1","type":"response","command":"get_state","success":true,"data":{"sessionId":"example-session","isStreaming":false,"messageCount":0}}
```

| 消息类别 | 方向 | 识别方式 |
| --- | --- | --- |
| 命令 | Java → Pi | `type` 是命令名。示例为每条命令分配一个字符串 `id`。 |
| 响应 | Pi → Java | `type` 为 `response`，随附原 `id` 和 `command`。成功时读取 `data`，失败时 `success` 为 `false` 并带有 `error`。 |
| 会话事件 | Pi → Java | `type` 可以是 `agent_start`、`message_update` 或 `agent_settled` 等。事件可能穿插在响应之间，通常使用会话生命周期来关联。 |
| 扩展 UI 消息 | 双向 | 支持的扩展会单独交换 UI 请求和响应。状态查询入口关闭扩展。 |

接入 `prompt` 时，先订阅事件，再发送命令。成功响应确认命令已接受、排队或由处理器消费。状态为 `started` 或 `queued` 时，继续读取事件，通过 `agent_settled` 判断会话何时没有后续自动工作，再从消息和事件判断执行结果。状态为 `handled` 时，处理器已接管命令，可以按其约定结束等待。 [Pi 1.6.1 RPC 命令](https://github.com/earendil-works/pi/blob/v1.6.1/packages/coding-agent/docs/rpc-commands.md#prompt) · [Pi 1.6.1 事件流](https://github.com/earendil-works/pi/blob/v1.6.1/packages/coding-agent/docs/json.md)

## Java 实现路径

1. `PipeRpcBridge` 根据 `--fixture` 或 `--pi` 构造 `ProcessBuilder`，逐项传入可执行文件和参数。`PiRpcSession` 启动子进程。CLI 提交 `get_state` 和 `get_messages`，然后分别等待和校验两条响应。[CLI](../src/main/java/bridge/rpc/PipeRpcBridge.java)
2. `request()` 为每条命令分配会话内唯一的字符串 ID，登记待响应项，再将完整帧放入发送队列。调用方拿到自己的 `Future`。只有写线程接触 stdin，管道写满时 stdout 和 stderr 的读取仍可继续。一次最多有 32 条在途请求，达到上限时，新提交会立即失败。[会话实现](../src/main/java/bridge/rpc/PiRpcSession.java)
3. stdout 由单个线程读取。遇到响应时核对 `id`、`command` 和布尔型 `success`，再完成对应的等待项。若出现未知 ID、错配的命令或格式错误，待响应项会收到会话错误。其他记录按到达顺序进入有界事件队列，调用方可用 `nextEvent(Duration)` 消费。队列可容纳 128 个事件，第 129 个未消费事件触发会话错误。CLI 输出的 `events skipped` 是该示例未处理的事件数。单帧最多 262,144 个 Java UTF-16 代码单元，非 BMP 字符占两个单元。
4. `finish(Duration)` 停止接收新请求，等待在途响应，关闭 stdin，并等待 stdout、stderr 和进程退出。CLI 给通信和正常收尾共 12 秒，超时类夹具使用 1.2 秒。超时或协议异常会进入 `close()`，先请求直接子进程终止，必要时强制终止。stderr 始终由独立线程读取并只保留总字节数。

## 故障对照

在构建之后可以逐项运行，例如 `java -cp 'target/classes:target/lib/*' bridge.rpc.PipeRpcBridge --fixture busy-stderr`。 [worker.py](../worker.py) · [verify.sh](../verify.sh)

| 场景 | 输出或症状 | 检查点 |
| --- | --- | --- |
| `normal` | 空闲状态和空消息列表 | 请求、响应与优雅退出 |
| `event` | `events skipped=1` | 响应之前出现事件时仍按 `id` 匹配 |
| `busy-stderr` | `stderr bytes=524288` | 子进程在首次回复前写 512 KiB 日志，读线程持续排空 stderr |
| `shutdown-output` | `child exit=0` | stdin EOF 后仍消费子进程最后写出的数据 |
| `timeout` | `session timed out` | 子进程不响应时触发时限和清理 |
| `early-exit` | `stdout EOF; child exit=7` | 读到 EOF 时保留子进程退出信息 |
| `invalid-json` | `invalid JSON on stdout` | 排查日志误写到协议流、JSON 格式或分帧 |
| `wrong-id` | `unexpected Pi RPC response id` | 检查响应是否对应当前请求 |
| `command-error` | `Pi RPC command failed: get_messages` | Pi 明确返回 `success:false` |
| `split-crlf` | `messages=2`、`events skipped=2` | 多字节 UTF-8 跨次写入，两条事件相邻，CRLF 分帧 |
| `invalid-utf8` | `invalid UTF-8 on stdout` | 消息内存在非法 UTF-8 字节 |
| `oversize` | `Pi RPC record exceeded` | 一条持续增长且尚无换行符的消息触及长度上限 |
| `truncated` | `truncated Pi RPC record` | 已经读到部分帧，子进程在 LF 前关闭 stdout |
| `wrong-command` | `unexpected Pi RPC response command` | ID 正确但应答的命令名与请求不符 |
| `missing-success`、`invalid-success` | `invalid success field` | 区分缺失、类型错误和显式的布尔 `false` |
| `missing-messages`、`invalid-streaming` | `get_messages omitted messages array` 或 `get_state omitted boolean isStreaming` | 校验两种成功响应各自的数据字段 |
| `term-resistant` | `session timed out`，直接子进程已退出 | 忽略 SIGTERM 的子进程被强制终止 |
| `late-exit` | `child exited with status 7` | 两次 RPC 都收到成功响应，仍保留进程最终失败状态 |

验证脚本还单独检查夹具收到未知模式名、Pi 可执行文件缺失和文件缺少执行权限。环境错误发生在创建 Pi 子进程前，可以先从文件路径、权限与启动参数定位。

## Linux 排查顺序

1. 启动失败时先检查执行环境。用 `command -v java`、`command -v python3` 或 `command -v pi` 核对可执行文件，再看 `java -version`、`node --version` 和 `pi --version`。`--fixture` 从当前工作目录查找 `worker.py`，直接运行 Java 命令时从仓库根目录启动。
2. 子进程还在运行时，可以把输出中的 `child pid` 填入 `pid`，用 `ps` 检查父子关系与状态，查看 `/proc` 下标准流指向的对象。

   ```bash
   ps -o pid,ppid,stat,comm -p "$pid"
   ls -l "/proc/$pid/fd/0" "/proc/$pid/fd/1" "/proc/$pid/fd/2"
   ```

3. 想观察短命子进程的启动和关闭，可用已安装的 `strace` 运行本地正常场景。`-f` 跟踪子进程，过滤后的输出包含创建管道、描述符重定向和等待进程的系统调用。 [Linux proc_pid_fd(5)](https://man7.org/linux/man-pages/man5/proc_pid_fd.5.html) · [strace(1)](https://man7.org/linux/man-pages/man1/strace.1.html)

   ```bash
   strace -f -e trace=execve,pipe,pipe2,dup2,close,wait4,waitid \
     java -cp 'target/classes:target/lib/*' bridge.rpc.PipeRpcBridge --fixture normal
   ```

4. 进程仍存活但请求无响应时，沿数据方向依次检查写入末尾的 LF、`flush()`、对 stdout 的持续消费，以及下游是否在等待更多数据。若日志出现在 stdout，先把它移到 stderr。若长期看不到 EOF，检查是否有后代进程仍持有管道写端。

## 验证边界与部署场景

### 同一会话的并发与断线

运行 `python3 tests/session_checks.py "$pi_bin"`。实测中，8 个调用线程从同一道屏障同时出发，4 次 `get_state` 和 4 次 `get_messages` 共用一个 Pi 1.6.1 进程，收到 8 个唯一的响应 ID，4 次状态查询指向同一 Pi 会话。另有测试进程刻意等到收齐 8 条命令，才逐条在响应前插入事件并倒序回复。两组测试分别验证真实 Pi 互通和确定性的乱序关联。[同会话测试](../tests/SessionChecks.java) · [测试进程](../tests/session_checks.py)

另外三个故障用例分别在 4 条请求在途时关闭 stdout、发送 129 个未消费事件，以及停止读取 stdin。前两项使调用方明确收到失败。第三项验证在途请求达到上限后新请求被拒绝，并且关闭会话仍能让已有等待项返回、回收直接子进程。客户端不会自动重发。RPC 请求 ID 的有效范围是当前连接。

### 工具执行中取消或断线

观察一个工具调用时，以 `tool_execution_start` 记录工具名和 `toolCallId`，收到对应的 `tool_execution_end` 才登记工具报告的成功或失败。若结束事件到达前连接中断，结果为 `UNKNOWN`。若结束事件已经到达，后续断线保留已确认的状态。Pi 的 `abort` 作用于当前运行，业务系统中已经提交的写入可能保留。[工具状态实现](../src/main/java/bridge/rpc/ToolExecution.java)

九项离线实测使用可查询的收据核实正常执行、写入前后取消、控制端断线但设备继续运行，以及取消已转交而确认丢失。跨账号用例额外验证另一账号取消活动工具得到 404、工具仍在等待，所属账号随后经 HTTP 取消成功并收到工具错误，设备端没有写入收据。遇到 `UNKNOWN`，可用原调用 ID 检查目标系统的收据。若设备仍在运行，即使暂时找不到收据，也可能随后完成写入。完整事件与收据对照见[工具执行记录](tool-execution.zh-CN.md)。

### JVM 退出后的进程树回收

直接运行 CLI 时，Java 负责启动并回收它的直接子进程。若工具可能创建后代且需要覆盖 JVM 突然退出，可将整个会话放进自己的 systemd 用户服务。JVM 作为主进程，退出后由用户服务管理器停止整个 cgroup。启动器设置 `KillMode=control-group`、`TimeoutStopSec=2s` 和 `SendSIGKILL=yes`。后代通过 `setsid()` 新建进程会话，其 cgroup 归属仍然保留。[会话启动器](../scripts/run-session.sh)

```bash
bash build.sh
bash scripts/run-session.sh --fixture normal
python3 tests/tree_checks.py
```

准备 systemd 254 或以上版本、正在运行的用户管理器和 cgroup v2。树测试还使用 Python 3.9 或以上版本的 pidfd 接口、相应 Linux 内核支持和本用户服务日志。测试分别让 JVM 正常退出、收到 SIGTERM 和收到 SIGKILL。每次都验证目标 cgroup 已空或移除，按 PID 和启动时间核对 JVM、子进程和忽略 SIGTERM 的孙进程均已消失，并让并行的对照会话完成自己的工作。若后代需要超时强杀，即使 RPC 查询和直接子进程已成功，服务管理器也可能报告停止超时。排查时应分别核对查询结果、服务状态和 cgroup。[进程树测试](../tests/tree_checks.py) · [验证记录](validation.zh-CN.md)

同一启动器也能托管真实设备端。编译完成后，运行 `python3 tests/supervised_devices.py "$pi_bin"` 可以在两个独立服务中启动真实 Pi，对其中一个 JVM 发送 SIGKILL，然后验证其 cgroup 已空、另一设备仍可用原 epoch 查询，以及设备凭据未被传给 Pi 子进程。这里的 `pi_bin` 是本机 Pi 可执行文件的绝对路径。[设备托管测试](../tests/supervised_devices.py)

### 多账号与多设备

`AccountRelay` 根据账号凭据查找已登记的设备归属，使用独立的设备凭据调用对应 `DeviceEndpoint`。两端均监听回环地址。跨主机通信由部署方提供 HTTPS 反向代理或经过认证的隧道。设备注册及凭据由管理员预配。

| 操作 | 路径 | 调用方应检查的字段 |
| --- | --- | --- |
| 列出名下设备 | `GET /v1/devices` | 当前账号已登记的设备 ID |
| 查询某设备的运行状态 | `GET /v1/devices/{device}/state` | 返回的 `device`、`session`（当前 epoch）、`isStreaming` |
| 取消该实例当前运行 | `POST /v1/devices/{device}/sessions/{epoch}/abort` | 成功时返回 `accepted`。确认丢失时保留“取消结果未知” |

一个 epoch 对应一次设备端会话实例。每个 epoch 至多转交一次取消。若设备端发现请求尚未入队，释放并发额度后仍可使用原 epoch 提交。若已入队但回执丢失，设备端会拒绝重复取消。设备端重启后会更换 epoch 并拒绝旧值。客户端先读状态再发取消，可避免把延迟到达的请求施加到重启后的会话。账号的状态查询和取消需要匹配设备归属。HTTP 接口没有发送 prompt 或执行任意命令的入口。[部署、凭据配置与 HTTP 示例](remote-control.zh-CN.md) · [远程测试](../tests/remote_checks.py)

在本机验证 HTTPS 链路时，先安装 OpenSSL，并确认 PATH 中有 JDK 的 `keytool`，然后运行 `python3 tests/tls_checks.py "$pi_bin"`。测试为本次运行生成临时证书与信任库。中继拒绝不受信的证书及主机名不匹配的证书，在信任与主机名均符合时，能够经本地 TLS 代理查询真实 Pi 并转交取消。[TLS 测试](../tests/tls_checks.py)

### 尚需在部署环境核对的条件

已验证的测试环境和结果见[验证记录](validation.zh-CN.md)。外部模型服务、真实第三方工具的副作用、不同物理设备间的网络与证书、设备断电后的持久化，以及高于本例上限的长会话负载，均应在实际部署条件下单独核对。


进一步阅读可以从 Pi 1.6.1 的消息类型和分帧实现开始，再对照两端如何启动、收发与关闭。 [协议类型](https://github.com/earendil-works/pi/blob/v1.6.1/packages/coding-agent/src/modes/rpc/rpc-types.ts) · [LF 分帧](https://github.com/earendil-works/pi/blob/v1.6.1/packages/coding-agent/src/modes/rpc/jsonl.ts) · [RPC 服务端](https://github.com/earendil-works/pi/blob/v1.6.1/packages/coding-agent/src/modes/rpc/rpc-mode.ts) · [TypeScript RPC 客户端](https://github.com/earendil-works/pi/blob/v1.6.1/packages/coding-agent/src/modes/rpc/rpc-client.ts)
