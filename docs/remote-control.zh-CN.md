# 按账号控制不同电脑上的 Pi

同一个账号可以关联多台设备。每台设备登记一个所有者和一个独立凭据，设备端负责启动或持有本机 Pi 的 RPC 会话。浏览器或其他控制客户端只连接账号中继。中继从已认证的账号查出设备绑定，再选取目标设备的地址和凭据。请求中没有可以覆盖这层关系的账号、目标主机或命令行参数。

```text
账号 A ─┐                   ┌─ 工作站 A1 → DeviceEndpoint → 本机 Pi
        ├─ AccountRelay ────┼─ 笔记本 A2 → DeviceEndpoint → 本机 Pi
账号 B ─┘                   └─ 工作站 B1 → DeviceEndpoint → 本机 Pi
```

### 路由使用的标识

| 标识 | 谁产生 | 用途 |
| --- | --- | --- |
| 设备 ID | 部署者在注册表中指定 | 用户选中电脑，中继按所有者检查权限 |
| HTTP `session` | 设备端点实例创建时生成的 UUID | 取消请求携带此值，重建端点后旧值失效 |
| 任务 UUID | 控制端在提交前生成 | 与账号、设备和设备实例一起定位某次任务，贯穿提交、进度、结果及取消 |
| Pi 的 RPC 请求 ID、工具调用 ID | 桥接器分配请求 ID，Pi 运行时报告工具调用 ID | 分别用于匹配本次响应和追踪实际执行的工具 |

独立设备命令保留一个用于状态查询的 Pi，并为每个远程文本任务启动一个全新的 Pi 进程。控制端通过带任务 UUID 的路由提交文本、按游标读取进度、查看结果或取消任务。宿主应用也可把三参数的 `new DeviceEndpoint(session, deviceId, deviceCredential)` 挂到已在执行工具的会话；这个嵌入入口只管理所传会话的状态和取消，事件由宿主消费。[任务操作指南](tasks.zh-CN.md) · [活动工具集成](../tests/ToolChecks.java)

这里的账号是控制服务的用户标识。模型配置与认证由设备上的 Pi 管理。用户的本次任务正文、公开进度和结果会经过中继；模型凭据、原始 RPC 记录及内部思考字段不通过任务 API 返回。若使用外部模型，设备会向选定的供应商提交任务正文。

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

在可达中继回环端口的客户端执行以下会话查询示例。账号凭据从已注入的变量传给 curl 的标准输入；需要 `jq` 提取会话标识。文本任务的 PUT 请求使用 JSON 正文。[发送任务与续看](tasks.zh-CN.md)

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

上表的会话级 `abort` 只处理基础 Pi 会话，每个设备实例至多派发一次。任务运行时设备状态显示忙，取消该任务须使用其专属的 `/tasks/{task}/cancel`；每份任务独立处理重复取消。设备前的反向代理应保留中继发出的 `Authorization`、`X-Pi-Principal`、`Content-Type`、请求正文和事件游标。中继根据已认证账号设置 `X-Pi-Principal`，用户填写的同名请求头不会改变归属。

| HTTP 状态 | 客户端应如何解释 |
| --- | --- |
| 401 / 404 | 凭据无效；或设备不属于本账号、目标路由不存在。使用其他有效账号也无法探测该设备的状态。 |
| 409 | 会话标识已过期，或当前实例已收到过取消。重新读取状态，并核对原任务记录。 |
| 410 | 本次设备实例已淘汰该账号的这条任务记录，同一 ID 的旧请求不能再次执行。 |
| 429 | 中继限制每账号同时转发 4 个请求、每设备 2 个请求；超额请求在转发前返回。读状态可稍后重试。 |
| 502 / 503 | 设备不可达、应答异常，或请求中断。取消的业务结果可能未知，应查询原记录。 |

每个进程使用有界的 HTTP 工作线程池和队列。账号、设备并发额度按单个中继实例计数；多个中继实例的统一配额、持久化审计、互联网大规模吞吐和跨物理主机故障转移均需单独设计和测量。单机实测包含两账号三设备、真实活动工具、HTTPS 正负例及 systemd 退出隔离。[实测环境与结果](validation.zh-CN.md)
