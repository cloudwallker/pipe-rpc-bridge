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

正常运行会打印子进程 PID。随后输出 `get_state OK, isStreaming=false`、`get_messages OK, messages=0` 和 `child exit=0, stderr bytes=0`。`verify.sh` 运行九个本地场景，检查退出码、关键输出和直接子进程的 PID 是否已退出。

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
| stdout `1` | `child.inputReader(UTF_8)` 读取 | RPC 响应和事件 |
| stderr `2` | `ProcessBuilder.redirectError(...)` 定向到临时文件 | 诊断日志 |

管道缓冲区的容量有限。写端在缓冲区满时等待，直到读端消耗足够的数据。读端在缓冲区空且仍有写端时等待。所有写端关闭后，读端先读完剩余数据，再看到 EOF。若读端全部关闭，写端会收到 `SIGPIPE` 或得到 `EPIPE`。只等待进程退出可能卡在写满的管道上。提前关闭 stdout 的读端可能打断子进程退出前的最后一次写入。 [Linux pipe(7)](https://man7.org/linux/man-pages/man7/pipe.7.html)

## Pi RPC 的 JSONL 消息

管道只传字节，Pi 用 LF（`\n`）标记一条 UTF-8 JSON 记录的结束。在 Java 端写入一条紧凑 JSON 和 LF 后立刻 `flush()`，才能及时把数据交给管道。读取时按 LF 切分，保留 JSON 字符串里的 Unicode 行分隔符。 [Pi 1.6.1 RPC 规范](https://github.com/earendil-works/pi/blob/v1.6.1/packages/coding-agent/docs/rpc.md)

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

1. `PipeRpcBridge.run()` 解析 `--fixture` 或 `--pi`，把可执行文件和参数逐项传给 `ProcessBuilder`，重定向 stderr，并打印子进程 PID。 [PipeRpcBridge.java](../src/main/java/bridge/rpc/PipeRpcBridge.java)
2. `exchange()` 在单个工作线程里运行。`query()` 先发 `get_state`，收到响应后再发 `get_messages`。`ReplyReader` 按 LF 读帧、验证响应的 `id`、`command` 和 `success`，跳过等待响应期间的事件，并限制单条记录的 Java 字符数。
3. 两条命令都成功后，`exchange()` 关闭子进程 stdin，随后持续读取并丢弃余下 stdout，直到 EOF。这让 Pi 有机会完成退出处理并写出末尾数据。
4. 主线程为交换过程设定 12 秒时限，包含写请求、等响应和读完退出数据。超时测试夹具把时限缩短到 1.2 秒。随后有界等待进程结束并检查退出码。异常路径先请求终止，再按需强制终止。stderr 临时文件在运行完成后清理，成功时输出文件字节数。

## 故障对照

在构建之后可以逐项运行，例如 `java -cp 'target/classes:target/lib/*' bridge.rpc.PipeRpcBridge --fixture busy-stderr`。 [worker.py](../worker.py) · [verify.sh](../verify.sh)

| 场景 | 输出或症状 | 检查点 |
| --- | --- | --- |
| `normal` | 空闲状态和空消息列表 | 请求、响应与优雅退出 |
| `event` | `events skipped=1` | 响应之前出现事件时仍按 `id` 匹配 |
| `busy-stderr` | `stderr bytes=524288` | 512 KiB 诊断数据走独立临时文件 |
| `shutdown-output` | `child exit=0` | stdin EOF 后仍消费子进程最后写出的数据 |
| `timeout` | `session timed out` | 子进程不响应时触发时限和清理 |
| `early-exit` | `stdout EOF; child exit=7` | 读到 EOF 时保留子进程退出信息 |
| `invalid-json` | `invalid JSON on stdout` | 排查日志误写到协议流、JSON 格式或分帧 |
| `wrong-id` | `unexpected Pi RPC response id` | 检查响应是否对应当前请求 |
| `command-error` | `Pi RPC command failed: get_messages` | 区分协议中的命令失败与子进程退出 |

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

## 生产环境需要扩展的地方

- 本实现只有两个串行查询。长会话可以用持续运行的 stdout 读循环，按 `id` 关联待响应请求，单独向使用方派发事件。为写入队列和事件缓冲设置容量，并在 EOF 或异常退出时完成所有待响应请求。
- Java 回收直接子进程。需要管理后代时，在部署层明确进程组或 systemd 服务单元的边界，规划父进程退出时的回收方式。
- stderr 当前写入临时文件。长期运行时应限制日志容量，并明确保留期限和可供排障的上下文。
- 当前进程继承启动环境和工作目录。部署时应指定工作目录、环境变量和可执行文件来源，并按服务所需权限运行。

进一步阅读可以从 Pi 1.6.1 的消息类型和分帧实现开始，再对照两端如何启动、收发与关闭。 [协议类型](https://github.com/earendil-works/pi/blob/v1.6.1/packages/coding-agent/src/modes/rpc/rpc-types.ts) · [LF 分帧](https://github.com/earendil-works/pi/blob/v1.6.1/packages/coding-agent/src/modes/rpc/jsonl.ts) · [RPC 服务端](https://github.com/earendil-works/pi/blob/v1.6.1/packages/coding-agent/src/modes/rpc/rpc-mode.ts) · [TypeScript RPC 客户端](https://github.com/earendil-works/pi/blob/v1.6.1/packages/coding-agent/src/modes/rpc/rpc-client.ts)
