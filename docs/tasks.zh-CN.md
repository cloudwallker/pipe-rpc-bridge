# 给名下设备的 Pi 发任务

独立设备端把远程用户提交的一段文本交给本机 Pi，再将本次执行的公开文本片段和最终答案交回给这个账号。设备端为每份任务启动全新的 Pi 进程，结束后回收；两个账号在不同设备上可以同时执行。设备的模型和凭据由设备所有者配置。任务的 RPC、工具选项、程序路径和模型选择由设备侧固定。

## 从终端执行一份任务

按[部署指南](remote-control.zh-CN.md)启动账号中继和设备。用设备服务实际使用的 Linux 用户确认其 Pi 已配置可用的文本模型（模型配置和认证可通过该用户的 `PI_CODING_AGENT_DIR` 提供）。设备侧的 `--offline` 禁用 Pi 启动阶段的联网操作；若选用网络模型，实际推理仍需要设备能访问该供应商。任务模式使用 `--no-session`、`--no-tools`、关闭 MCP、扩展发现和项目上下文的选项。远程任务支持摘要、问答、改写等文本工作。[Pi 1.6.1 CLI](https://github.com/earendil-works/pi/blob/v1.6.1/packages/coding-agent/docs/cli.md)

在控制端将已配发的账号凭据注入环境变量 `PI_ACCOUNT_CREDENTIAL`。客户端默认访问 `http://127.0.0.1:9000`；跨机器可在 `--device` 前加 `--relay https://你的中继域名`，使用受信证书或先连好本地隧道。示例中的 `desk` 换成账号名下的设备 ID。

```bash
printf '%s' '请把“周五例会延至下午三点，会议室不变”改成一条通知。' |
  python3 scripts/pi-task.py --device desk run > answer.txt
cat answer.txt
```

提交前，客户端会将 `device`、`session` 和 `task` 打印到标准错误。随后同一终端会陆续显示带序号的运行状态和文本，结果单独写入 `answer.txt`。每次运行生成一个新的任务 UUID。要续看同一次执行，可将刚才显示的两个 UUID 填入下列命令。进度已经显示到第 5 条时使用 `--after 5`；从头查看可省略该参数。

```bash
python3 scripts/pi-task.py --device desk watch "$session" "$task" --after 5
python3 scripts/pi-task.py --device desk cancel "$session" "$task"
```

关掉客户端只会停止观察，设备仍继续运行。如果提交响应在途中丢失，先按已有 ID 读取任务。确需重试时，向 `run --session "$session" --task "$task"` 提供**完全相同的原文**，包含原有换行。设备仅派发一次该 ID 的 prompt。供应商自己的网络或模型重试由 Pi 管理。

## 跨环境交接一份任务

Windows、macOS、Linux 都可用 Python 控制已有中继。先从仓库根目录运行 `python3 scripts/doctor.py --profile client`。Windows 可用 `py -3`。控制端需已配发的账号凭据和中继地址。进程从 `PI_ACCOUNT_CREDENTIAL` 读取凭据；中继使用回环默认值，或通过全局参数 `--relay https://relay.example.org` 指定真实部署的 HTTPS 地址。

本机 `http://127.0.0.1` 中继始终直连，即使终端设置了 HTTP 代理也能使用；外部 HTTPS 中继沿用系统代理设置。

| 子命令 | 标准输出 | 何时返回 |
| --- | --- | --- |
| `devices` | 当前账号绑定的设备名 JSON 数组，如 `["desk"]` | 中继返回列表时 |
| `--device DEVICE submit` | 含 `device`、`session`、`task`、`state` 的 JSON 快照 | 中继确认提交后 |
| `--device DEVICE result SESSION TASK` | 同一任务的 JSON 快照，成功终态含完整 `text` | 读到当前状态后，在途任务也立即返回 |
| `--device DEVICE watch SESSION TASK --after N` | 成功结束时输出最终文本，进度写到标准错误 | 观察到终态或到达观察时限时 |

对 `devices`、`submit`、`result`，退出码 0 表示这次请求成功。判断任务是否成功要看 JSON 的 `state`。`queued` 和 `running` 还在执行，`failed`、`unknown` 和 `cancelled` 按各自的终态处理。HTTP 请求失败时读取标准错误。收到 404 时先核对账号、设备和任务标识。读结果遇到 409 时检查设备是否已重启并生成新实例；提交遇到 409 还需核对是否用同一任务 ID 提交了不同原文，包括换行差异。410 表示当前实例已淘汰该记录。[设备路由](../src/main/java/bridge/rpc/DeviceEndpoint.java) · [任务去重](../src/main/java/bridge/rpc/DeviceTasks.java)

这三个命令的机器输出使用 UTF-8。`submit` 原样保留输入中的 LF、CRLF 和单独的 CR，重试时可直接重用同一份 UTF-8 字节。已有的 `run` 和 `watch` 使用调用方的流编码；在 Windows 将它们的中文或表情输出重定向给另一程序时，可用 `py -3 -X utf8 scripts/pi-task.py ...`。

下面这段 Python 可从 Windows、macOS 或 Linux 的仓库根目录运行。示例把技术手册里的 APT 签名章节和一个问题交给设备 Pi。将 `desk` 换成账号列表里选定的设备名。两个子进程之间直接传 UTF-8 字节，中文和末尾换行均能保留。只想预览资料时，可单独运行 `python3 scripts/project-context.py signing`。[可选主题与复制方法](../AGENTS.md#给只能接收文本的-ai-提问)

```python
import json
import subprocess
import sys

cli = [sys.executable, "scripts/pi-task.py"]
devices = json.loads(subprocess.check_output([*cli, "devices"]))
device = "desk"
if device not in devices:
    raise SystemExit("所选设备不在此账号的列表中")

prompt = subprocess.check_output([
    sys.executable, "scripts/project-context.py", "signing",
    "--question", "请按顺序解释客户端从公钥到 DEB 验证了哪些内容。",
])
handle = json.loads(subprocess.check_output(
    [*cli, "--device", device, "submit"],
    input=prompt,
))
print(json.dumps({key: handle[key] for key in ("device", "session", "task")}))
```

在另一台电脑或另一个 Agent 中使用同一个中继和账号，把交接记录里的三个值代入 `python3 scripts/pi-task.py --device DEVICE result SESSION TASK`。只需再看新增进度时，同时交接最后读到的事件序号。提交时若没收到 JSON，先用标准错误中已经打印的原始标识查询。重新生成 UUID 会创建另一份任务。[仓库操作指南](../AGENTS.md)

## HTTP 协议

所有操作均需账号 Bearer 凭据，先从 `GET /v1/devices` 选择设备，再用 `GET /v1/devices/{device}/state` 获取当前设备实例的 `session`。以下路径用 `T` 表示 `/v1/devices/{device}/sessions/{session}/tasks/{task}`；任务 ID 使用小写带连字符的标准 UUID。

| 操作 | 请求 | 应答 |
| --- | --- | --- |
| 提交文本 | `PUT T`，`Content-Type: application/json`，正文仅含 `{"prompt":"要处理的文字"}` | 202；相同请求重试返回已存在任务的快照。相同 ID 换成不同正文返回 409。 |
| 看执行过程 | `GET T/events?after=0` | 200；按序号返回 `events`，每条有 `seq`、`kind`，公开文本增量还有 `text`。 |
| 取当前状态或结果 | `GET T/result` | 200；`succeeded` 时有最终 `text`，`failed` 和 `unknown` 带固定错误码。 |
| 取消该任务 | `POST T/cancel`，空请求体 | 200；随后读事件及结果，确认最终状态。重复取消不会再发一次 abort，已结束的任务返回原状态。 |

每个成功应答都带 `device`、`session`、`task`、`state`。一次 `PUT` 返回 202 表示设备已接收任务。Pi 的 `prompt` 确认启动后状态变为 `running`；中间片段来自 `message_update` 的公开文本。设备从最后一份助手 `message_end` 取文本并等待 `agent_settled`，结束状态为 `succeeded`、`failed`、`cancelled` 或 `unknown`。模型内部思考、供应商诊断、完整消息历史都不会出现在任务应答中。[上游 prompt 与回执](https://github.com/earendil-works/pi/blob/v1.6.1/packages/coding-agent/docs/rpc-commands.md#prompt) · [设备端实现](../src/main/java/bridge/rpc/DeviceTasks.java)

### 用游标续读

从 `after=0` 开始，将应答的 `next` 保存为下次的 `after`。每页最多 16 条事件。若 `more=true`，立即取下一页；队列暂时读完时可隔 250 毫秒再查。页面上的 `state` 是请求时的任务状态，即使已结束，仍可能有后续页面。读完后再取 `/result` 可得到完整文本。

每个任务只保留最近 128 条事件。`first` 是当前最早可读的序号；若请求的范围已发生淘汰，设备返回 `lost=true` 和现存事件。此时界面可显示“较早进度已过期”，完成后从 `/result` 取得最终稿。游标超过当前最大序号返回 400。

### 归属、限额与保留期

- 中继先验证账号，再按设备登记关系选取上游地址和设备凭据。中继将**已认证的账号**发给设备。设备以账号和任务 ID 查记录，中继返回响应前再核对账号、设备、设备实例、任务 ID。设备改绑后，新所有者即使持有原任务 URL 也无法读取、改写或取消原任务。错误设备的应答返回 502。
- 一台设备同时最多执行 1 份任务，不同设备独立。设备正忙时，新的任务得到 429。中继同时转发额度是每账号 4 个、每设备 2 个 HTTP 请求。任务在设备侧异步运行，进度轮询不需要持续占用转发连接。
- JSON 正文最多 16 KiB，prompt 最多 2048 个 UTF-16 代码单元。空文本和以 `/` 或 `!` 开头的命令会被拒绝。输出上限是 8192 个 UTF-16 代码单元；超限返回 `failed / output_limit`。每份任务时限 120 秒；已派发取消而 5 秒内未收到结算时会标记未知。超时或进程失联后，网关不会自动重发原任务。
- 结果保存在设备进程内存中，每个设备实例保留最近接收的 32 份记录。被淘汰的 ID 返回 410，仍不能重放；每个实例最多记录 4096 个已用的账号与 ID 组合，达到上限后拒绝接收新 ID。重启后生成新 `session`，旧链接返回 409，旧结果随进程退出而消失。需要长期保留的答案请在有效期内保存。

## 两个账号如何验证隔离

测试让两个独立 Pi 同时接收**相同的任务 UUID**，正文分别包含独立标记、`19 + 23` 和 `203 + 71`。本地模型读到真实 prompt 后计算答案，输出首段文本并暂停。等两个账号都从自己的事件接口读到独特标记、确认两份任务同时处于 `running` 后，测试才放行。随后用游标续读所有片段，逐字比对每个账号自己的标记和最终答案，并核对同一次请求进入模型的次数。

另有双向越权、设备改绑、客户端重连、取消一方、重启设备、TLS 转发及串错应答的测试。Linux 支持无特权用户和网络命名空间时，脚本还会把两个设备 JVM 和各自的 Pi 放在不同网络栈，在第三个网络栈运行中继，并重跑任务矩阵。模型和标记均来自测试夹具，无需外部推理账号。[测试脚本](../tests/task_checks.py) · [模型夹具](../tests/task_model.ts) · [验证记录与原始输出](validation.zh-CN.md)

```bash
bash build.sh
python3 tests/task_checks.py "$(command -v pi)"
python3 tests/task_checks.py "$(command -v pi)" --isolated-devices
```
