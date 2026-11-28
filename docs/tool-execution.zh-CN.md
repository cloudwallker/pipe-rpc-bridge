# Pi 工具执行期间的取消与断线

Pi 的 `prompt` 返回 `disposition=started` 后，工具可能还在等待、正在修改数据，或已经完成修改。Java 从当前 Pi 会话的 `tool_execution_start` 创建一个 `ToolExecution`，按工具名和 `toolCallId` 关联 `tool_execution_end`。收到结尾后分别记录 `REPORTED_SUCCESS`、`REPORTED_ERROR`。如果客户端先丢失连接，运行中的调用进入 `UNKNOWN`。已经收到的终态会保留。[Java 实现](../src/main/java/bridge/rpc/ToolExecution.java) · [Pi v1.6.1 RPC 命令](https://github.com/earendil-works/pi/blob/v1.6.1/packages/coding-agent/docs/rpc-commands.md)

## 九个实测结果

在 Linux（WSL2）上运行 Pi 1.6.1。模型由 Pi 自带的 `fauxProvider` 按次序给出预设输出。真实的 Pi 进程解析 prompt、调用扩展、产生工具事件、响应 abort；真实的 Java 会话读取事件。测试为每次运行分配独立的临时 HOME、配置目录与工作目录。[固定模型与测试工具](../tests/tool_fixture.ts) · [上游 faux provider](https://github.com/earendil-works/pi/blob/v1.6.1/packages/ai/src/providers/faux.ts)

测试工具只在工作目录内创建一份收据，写入当前调用 ID。创建收据就是本例的业务效果。工具在创建前后各设一个可以暂停的检查点，因此测试可以准确地在指定时点操作。工具每次进入都会另行追加调用记录，收到取消信号后也会记录调用 ID。每一行均实际核对了调用记录恰好一条，并核对可用收据与取消记录的 ID。

| 场景 | 控制端实际收到的工具状态 | 工具收到取消 | 最终收据 |
| --- | --- | --- | --- |
| 正常完成 | `REPORTED_SUCCESS` | 否 | 有 |
| 写入前取消 | `REPORTED_ERROR` | 是 | 无 |
| 写入后取消 | `REPORTED_ERROR` | 是 | 有 |
| 写入前断线，设备继续执行 | `UNKNOWN` | 否 | 有 |
| 写入后、工具结束事件前断线 | `UNKNOWN` | 否 | 有 |
| 工具结束事件到达后、回合结束事件前断线 | `REPORTED_SUCCESS` | 否 | 有 |
| 写入前发出取消，取消确认丢失 | `UNKNOWN` | 是 | 无 |
| 写入后发出取消，取消确认丢失 | `UNKNOWN` | 是 | 有 |
| 写入前经账号中继发起 HTTP 取消 | `REPORTED_ERROR` | 是 | 无 |

断线用例实际关闭位于私有临时目录的 Unix 域套接字，设备端 Pi 的 stdin/stdout 持续连接到测试驱动。写入前断线时，驱动在关闭连接时核对收据仍未创建，等客户端记录 `UNKNOWN` 后再放行，最后读到设备端创建的收据。取消确认丢失的两行先把 `abort` 转交给 Pi，再截断返回通道，客户端的取消请求随连接结束而失败。驱动独立读取 Pi 的工具结束与回合结束事件，并检查收据。上述断线场景覆盖控制端连接中断且设备存活。[测试驱动](../tests/tool_checks.py) · [Java 接收端](../tests/ToolChecks.java)

最后一行在同一 Linux 主机上跑通账号、设备与工具的完整取消路径。设备在本地启动固定工具，将 `DeviceEndpoint` 绑定到该活动 Pi 会话。控制端经环回 HTTP 访问另一个 JVM 中的 `AccountRelay`。已绑定账号先读到 `isStreaming=true`，另一有效账号即使持有设备名与会话 ID，发起取消也返回 404，工具仍在等待。已绑定账号随后收到 200 和匹配的会话 ID，重复取消返回 409，再次查询同一会话得到 `isStreaming=false`。设备侧同时核对 `tool_execution_end.isError=true`、`agent_settled.aborted=true`、调用次数为一，并确认没有收据。[账号中继](../src/main/java/bridge/rpc/AccountRelay.java) · [设备端点](../src/main/java/bridge/rpc/DeviceEndpoint.java)

## 重连时如何核对

1. 先恢复账号与设备的授权关系，并定位原 Pi 会话。将工具调用 ID 与设备、会话一起保存，防止在另一个用户或设备的记录中寻找同名工具。
2. 若已收到 `tool_execution_end`，保留该工具的执行结果。表中“写入后取消”表明，工具报告错误时也可能已经完成写入。回合是否结束需要单独的回合事件。
3. 若结果未知，读取目标系统可独立查询的记录。本例可读取收据并比较调用 ID。运行中的工具仍可能在查询后写入，暂时查无记录时应继续保留未知状态。没有可查记录时交由业务处理，避免自动重新提交原操作。
4. 有重试要求的业务应在首次提交前分配稳定操作 ID，并由真正写入数据的系统执行幂等约束。此处每个测试只提交一次，也只统计到一次工具调用。机器断电、磁盘持久化以及第三方服务的重复执行需要各自的验证。

`abort` 作用于当前 Pi 会话的运行，本例中一个工具的 `toolCallId` 仅用于关联事件。远程控制端发起取消前应确认当前账号、目标设备与会话仍匹配。工具可以通过 `AbortSignal` 合作结束，已经提交的外部操作需要单独核对。[Pi v1.6.1 的 abort 定义](https://github.com/earendil-works/pi/blob/v1.6.1/packages/coding-agent/docs/rpc-commands.md#abort)

## 复跑

在仓库根目录运行，确保 `pi`（1.6.1）、相匹配的 Node、Python 3 和 JDK 在 PATH 中。脚本调用 `build.sh` 校验 Jackson 依赖并编译，然后运行九个用例。模型推理全程离线。首次构建可能需要从 Maven Central 下载依赖。

```bash
pi --version
python3 tests/tool_checks.py "$(command -v pi)"
```

正常输出为九行以 `PASS` 开头的结果。每行给出客户端状态、实际调用次数、收据数和工具是否接到取消信号。断言失败会返回非零状态。

## 设备端拒绝入队与回执丢失

另有两项故障测试使用可控制应答的本地协议进程，连接真实的 Java 会话和 HTTP 设备端点。两种情况都会返回 HTTP 503，客户端可采取的动作取决于请求到达了哪一步。[设备端回归测试](../tests/DeviceAdmissionChecks.java)

| 故障时点 | 首次取消 | 再次取消与设备记录 |
| --- | --- | --- |
| 32 个查询均已到达协议进程且尚未返回，取消无法入队 | 503，`request not queued` | 释放查询后，以原会话 ID 再次取消获 200，再重复一次获 409。进程累计收到一次取消 |
| 取消已到达协议进程并记录，进程持续服务但丢弃此次回执 | 503，`abort outcome unknown` | 原会话 ID 再次取消获 409，后续状态查询获 200。进程累计收到一次取消 |

运行 `python3 tests/session_checks.py` 即可独立复现这两项。测试直接访问设备端点，上表中的 HTTP 状态码和错误正文对应设备端这一跳。
