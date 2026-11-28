# Pipe RPC Bridge 中文指南

Pipe RPC Bridge 在 Linux 上用 Java 启动 Pi，并通过标准输入和输出查询会话状态。这条链路展示了如何启动子进程、按行读写 JSON、匹配响应，以及在正常退出和故障时回收进程。Python 脚本提供可重复触发的故障场景。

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

正常运行会打印子进程 PID。随后输出 `get_state OK, isStreaming=false`、`get_messages OK, messages=0` 和 `child exit=0, stderr bytes=0`。`verify.sh` 用本地子进程构造协议与进程故障，检查退出码、关键输出以及直接子进程是否已退出。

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
)
```

真实 Pi 检查会得到 `PASS real-pi`。验证脚本给 Pi 一个临时配置目录。Java 启用 RPC 模式和内存会话，关闭自动网络活动、工具、MCP、扩展和资源扫描中的技能、模板与项目上下文，并用 `--no-approve` 跳过需要信任的项目本地资源。检查只读取会话状态和消息列表，无需模型账号。 [Pi 1.6.1 CLI 参数](https://github.com/earendil-works/pi/blob/v1.6.1/packages/coding-agent/docs/cli.md)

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

以下是两条请求，依次写入子进程 stdin。

```jsonl
{"id":"1","type":"get_state"}
{"id":"2","type":"get_messages"}
```

一个空会话的响应可以简化成下面两条记录。`get_state` 读取运行状态，`get_messages` 返回会话消息数组。实际 `get_state` 响应还包含其他状态字段。

```jsonl
{"id":"1","type":"response","command":"get_state","success":true,"data":{"sessionId":"example-session","isStreaming":false,"messageCount":0}}
{"id":"2","type":"response","command":"get_messages","success":true,"data":{"messages":[]}}
```

| 消息类别 | 方向 | 识别方式 |
| --- | --- | --- |
| 命令 | Java → Pi | `type` 是命令名。示例为每条命令分配一个字符串 `id`。 |
| 响应 | Pi → Java | `type` 为 `response`，随附原 `id` 和 `command`。成功时读取 `data`，失败时 `success` 为 `false` 并带有 `error`。 |
| 会话事件 | Pi → Java | `type` 可以是 `agent_start`、`message_update` 或 `agent_settled` 等。事件可能穿插在响应之间，通常使用会话生命周期来关联。 |
| 扩展 UI 消息 | 双向 | 支持的扩展会单独交换 UI 请求和响应。示例运行时关闭扩展。 |

接入 `prompt` 时，先订阅事件，再发送命令。成功响应确认命令已接受、排队或由处理器消费。状态为 `started` 或 `queued` 时，继续读取事件，通过 `agent_settled` 判断会话何时没有后续自动工作，再从消息和事件判断执行结果。状态为 `handled` 时，处理器已接管命令，可以按其约定结束等待。 [Pi 1.6.1 RPC 命令](https://github.com/earendil-works/pi/blob/v1.6.1/packages/coding-agent/docs/rpc-commands.md#prompt) · [Pi 1.6.1 事件流](https://github.com/earendil-works/pi/blob/v1.6.1/packages/coding-agent/docs/json.md)

## Java 实现路径

1. `PipeRpcBridge.run()` 解析 `--fixture` 或 `--pi`，把可执行文件和参数逐项传给 `ProcessBuilder`。启动后打印子进程 PID，并让一个独立线程持续排空 stderr。 [PipeRpcBridge.java](../src/main/java/bridge/rpc/PipeRpcBridge.java)
2. `exchange()` 在工作线程里运行。`query()` 先发 `get_state`，收到响应后再发 `get_messages`。`ReplyReader` 检查响应的 `id`、`command` 和布尔型 `success`。等待期间读到的事件会计数后跳过。每帧最多 262,144 个 Java UTF-16 代码单元，非 BMP 字符占两个单元。
3. 两条命令都成功后，`exchange()` 关闭子进程 stdin，随后持续读取并丢弃余下 stdout，直到 EOF。这让 Pi 有机会完成退出处理并写出末尾数据。
4. 主线程为 RPC 交换设定 12 秒时限，包含写请求、等响应和读完退出数据。超时类夹具使用 1.2 秒时限。随后有界等待进程结束并检查退出码。异常路径先请求终止，再按需强制终止。单独的 stderr 读线程以固定内存持续排空管道，成功时报告累计字节数。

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

| 范围 | 目前的证据 | 扩展时如何验收 |
| --- | --- | --- |
| 两条只读命令 | 真实 Pi 1.6.1 在 WSL Ubuntu 中回答 `get_state` 和 `get_messages`，新会话空闲并正常退出。 | 固定目标 Pi 版本，分别验证已有会话、大消息列表和版本升级后的数据结构。 |
| 独立会话并行启动 | 在 WSL Ubuntu 上额外同时运行了三个 Java 客户端，每个客户端各自启动 Pi 1.6.1，使用独立的工作目录和配置目录。工作目录及可执行文件路径包含空格和中文。三次均收到两条查询响应，直接子进程均已退出。 | 在目标服务账户下复测实际安装路径、字符集和并发数量，并记录启动延迟及资源占用。 |
| 管道及协议故障 | 上表中的行为由本地夹具触发，可逐项复现。 | 为真实业务选择帧长和请求期限。如果消息列表超过当前 262,144 单元的上限，调用会失败。 |
| 多调用方、乱序响应和事件 | 当前每次仅有一个请求在途，`events skipped` 表示读到并跳过的事件数。 | 用唯一 ID 关联待响应请求。让两个响应以相反顺序到达，并在两者之间插入事件。验证调用方只收到自己的响应，慢订阅者不会拖住整个 stdout 读循环。 |
| 断连和重试 | EOF、提前退出和超时会结束本次查询。客户端没有自动重发。 | 让子进程在接收命令后、回复前退出。读取操作可在明确的新会话中重查。对会触发工具或写入的命令，先核实原操作结果，再按操作幂等约定决定是否重试。请求 ID 只用于匹配响应。 |
| 真实模型、工具与长会话 | 上文的 `prompt` 应答及 `agent_settled` 语义来自上游文档。真实联调仅使用状态查询。 | 在受控模型和测试工具上分别验证接受、流式输出、工具失败、取消及最终结果，记录会话和工具的终态。 |
| 宿主中断与后代进程 | 正常和故障路径检查 Java 启动的直接子进程。 | 在独立服务单元中终止 JVM，并模拟后代持有管道写端。核对所有后代的退出、文件描述符释放和服务重启行为。 |
| 资源和运行环境 | 单帧长度有上限，stderr 只计数。当前进程继承启动环境和工作目录。 | 在目标发行版、容器和服务账户下核对可执行文件与权限。用预期的并发和输出速率测量内存、CPU、文件描述符、响应耗时及日志保留需求。 |


进一步阅读可以从 Pi 1.6.1 的消息类型和分帧实现开始，再对照两端如何启动、收发与关闭。 [协议类型](https://github.com/earendil-works/pi/blob/v1.6.1/packages/coding-agent/src/modes/rpc/rpc-types.ts) · [LF 分帧](https://github.com/earendil-works/pi/blob/v1.6.1/packages/coding-agent/src/modes/rpc/jsonl.ts) · [RPC 服务端](https://github.com/earendil-works/pi/blob/v1.6.1/packages/coding-agent/src/modes/rpc/rpc-mode.ts) · [TypeScript RPC 客户端](https://github.com/earendil-works/pi/blob/v1.6.1/packages/coding-agent/src/modes/rpc/rpc-client.ts)
