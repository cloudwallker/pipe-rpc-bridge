# 按账号控制不同电脑上的 Pi

同一个账号可以关联多台设备。每台设备登记一个所有者和一个独立凭据，设备端负责启动或持有本机 Pi 的 RPC 会话。浏览器或其他控制客户端只连接账号中继。中继从已认证的账号查出设备绑定，再选取目标设备的地址和凭据。请求中没有可以覆盖这层关系的账号、目标主机或命令行参数。

```text
账号 A ─┐                   ┌─ 工作站 A1 → DeviceEndpoint → 本机 Pi
        ├─ AccountRelay ────┼─ 笔记本 A2 → DeviceEndpoint → 本机 Pi
账号 B ─┘                   └─ 工作站 B1 → DeviceEndpoint → 本机 Pi
```

### 一台设备上的三个标识

| 标识 | 谁产生 | 用途 |
| --- | --- | --- |
| 设备 ID | 部署者在注册表中指定 | 用户选中电脑，中继按所有者检查权限 |
| HTTP `session` | 设备端点实例创建时生成的 UUID | 取消请求携带此值，重建端点后旧值失效 |
| Pi 的 RPC 请求 ID、工具调用 ID | 桥接器分配请求 ID，Pi 运行时报告工具调用 ID | 分别用于匹配本次响应和追踪实际执行的工具 |

中继提供查询和取消两个远程操作。独立设备命令会启动一个离线、关闭工具的 Pi，可用于验证部署。应用已有正在执行工具的 Pi 时，应把 `new DeviceEndpoint(session, deviceId, deviceCredential)` 挂到**同一个** `PiRpcSession`，让原有事件消费者继续调用 `nextEvent`。启动第二个 Pi 会得到另一份会话状态。仓库里的集成测试演示了如何将端点挂到活动工具上。[活动工具集成](../tests/ToolChecks.java) · [工具取消实测](tool-execution.zh-CN.md)

这里的账号是控制服务的用户标识。调用模型所需的供应商账号及其配置由目标电脑上的 Pi 管理。绑定设备时，中继只需要设备控制凭据；模型凭据和对话历史都留在设备侧。

### 从本机验证到多台电脑

1. 在中继和设备安装 Java 17+ 并运行 `bash build.sh`。每个设备配置唯一 ID、一个独立的高熵随机凭据和独立的工作目录或 Pi 配置目录。中继需要每个账号和每台设备各自的凭据；同一个值跨账号或跨角色复用会导致中继拒绝启动。
2. 在设备上将私密值注入 `PI_DEVICE_CREDENTIAL`，在中继上按下方注册表的变量名注入对应值。可用秘密管理服务或受限的服务环境文件。支持 32–256 个 URL 安全字符（字母、数字、下划线、短横线），建议由 32 个随机字节生成。设备凭据只交给设备端点和中继。独立启动器会在启动 Pi 前从子进程环境移除 `PI_DEVICE_CREDENTIAL`。
3. 使用下列命令运行设备。每台机器可复用相同的本机端口；同一台机器模拟多个节点时为每个节点分配独立端口。Linux 的进程树回收依赖可用的 systemd 用户管理器及 cgroup，脚本需要 systemd 254+。脚本前台等待所建服务，测试期间保持终端运行。
4. 两个 Java HTTP 服务均只监听本机 IPv4 回环。跨电脑时，把每个设备的回环端口接到中继可达的、带有效证书的 HTTPS 反向代理，或经受控隧道映射到中继机器上各自的回环端口。用户在其他电脑上访问中继时也需经过 HTTPS 入口或自己的受控隧道。中继验证设备证书和主机名，使用私有 CA 时需配置 JVM 信任库。HTTP 明文的设备地址只接受 `127.0.0.1`；中继不跟随重定向。
5. 启动中继后，控制端使用自己的账号凭据列设备、查状态，再取消选定实例。所有者、地址和凭据在启动时载入。改绑或撤销时，更新注册表并重启中继；设备凭据轮换时还需更新并重启对应设备端点，监督回收旧服务。此实现采用预配账号和设备，生产身份系统接入及设备主动穿透 NAT 需由部署侧提供。

设备命令，`PI_BIN` 指向已安装的 Pi 可执行文件。

```bash
PI_BIN=$(command -v pi)
bash scripts/run-session.sh --device desk 9011 "$PI_BIN"
```

在中继机器创建 `bindings.json`。本例第一台设备通过本机或本地隧道到达，第二台通过部署者配置的 HTTPS 入口到达。将示例域名换成实际设备入口。

```json
{
  "accounts": [
    { "id": "account-a", "credentialEnv": "ACCOUNT_A_ACCESS" },
    { "id": "account-b", "credentialEnv": "ACCOUNT_B_ACCESS" }
  ],
  "devices": [
    { "id": "desk", "owner": "account-a", "credentialEnv": "DESK_ACCESS", "baseUrl": "http://127.0.0.1:9011" },
    { "id": "studio", "owner": "account-b", "credentialEnv": "STUDIO_ACCESS", "baseUrl": "https://studio.example.invalid" }
  ]
}
```

```bash
java -cp 'target/classes:target/lib/*' bridge.rpc.AccountRelay bindings.json 9000
```

在可达中继回环端口的客户端执行以下示例。账号凭据从已注入的变量传给 curl 的标准输入；需要 `jq` 提取会话标识。接口均使用空请求体。

```bash
devices=http://127.0.0.1:9000/v1/devices
account_request() {
    curl --fail-with-body --silent --show-error --config - "$@" <<EOF
header = "Authorization: Bearer ${ACCOUNT_A_ACCESS}"
EOF
}
account_request "$devices"
state=$(account_request "$devices/desk/state")
printf '%s\n' "$state"
session=$(jq -er '.session' <<<"$state")
# 用户确认目标后，向刚刚读取的会话发出取消
account_request -X POST "$devices/desk/sessions/$session/abort"
```

### 请求的可见范围

| 调用 | 对拥有设备的账号返回什么 |
| --- | --- |
| `GET /v1/devices` | 本账号配置的设备 ID。设备离线时仍在清单里。|
| `GET /v1/devices/{id}/state` | 设备 ID、当前端点的会话标识、Pi 当前的 `isStreaming` 布尔值。|
| `POST /v1/devices/{id}/sessions/{session}/abort` | Pi 确认该请求后返回设备 ID、会话标识和 `accepted: true`。工具的退出、业务写入和回合结束各有独立证据。|

每个端点实例对本会话至多派发一次取消。两个控制端同时点击时，只有一个请求取得派发权。已入队后丢失应答则保留防重记录；若 Pi RPC 在入队前同步拒绝，端点释放名额。该标识覆盖端点的生命周期。需要对连续的多个任务分别授权取消时，宿主应为每个独立作业绑定独立的端点生命周期，结束旧绑定后再接受新作业。远程接口目前没有创建任务、发送 prompt 或读取消息内容的路由。

| HTTP 状态 | 客户端应如何解释 |
| --- | --- |
| 401 / 404 | 凭据无效；或设备不属于本账号、目标路由不存在。使用其他有效账号也无法探测该设备的状态。 |
| 409 | 会话标识已过期，或当前实例已收到过取消。重新读取状态，并核对原任务记录。 |
| 429 | 中继限制每账号同时转发 4 个请求、每设备 2 个请求；超额请求在转发前返回。读状态可稍后重试。 |
| 502 / 503 | 设备不可达、应答异常，或请求中断。取消的业务结果可能未知，应查询原记录。 |

每个进程使用有界的 HTTP 工作线程池和队列。账号、设备并发额度按单个中继实例计数；多个中继实例的统一配额、持久化审计、互联网大规模吞吐和跨物理主机故障转移均需单独设计和测量。单机实测包含两账号三设备、真实活动工具、HTTPS 正负例及 systemd 退出隔离。[实测环境与结果](validation.zh-CN.md)
