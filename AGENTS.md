# 项目导读与操作指南

本项目让用户给自己名下的 Linux 设备发文本任务、看进度、取结果。控制电脑运行 Python CLI 或 Electron，账号中继和设备服务用 Java，设备端启动上游基于 Node.js 的 Pi，通过 stdin/stdout 交换逐行 JSON。让能访问仓库的 AI 先读本页，再按问题打开一份资料、一处实现和一组测试。通过远程任务入口给 Pi 提问时，要在输入中附上相关摘录，该入口关闭了项目上下文和技能加载。除另有说明，命令从仓库根目录执行。[设备启动参数](src/main/java/bridge/rpc/DeviceEndpoint.java)

## 给只能接收文本的 AI 提问

已安装桌面端 0.1.3 时，可从登录页进入“离线查阅手册”，选择章节、补充问题，展开完整预览后复制给其他 AI。在账号已连接的任务表单选择主题，可将同样的内容发给名下设备。[桌面操作](docs/desktop.zh-CN.md)

有仓库副本时，可以用 Python 3.7+ 在终端导出同一主题。Windows 可把 `python3` 换成 `py -3` 或 `python`。

```sh
python3 scripts/project-context.py --list
python3 scripts/project-context.py packaging --question "在 arm64 上窗口能打开，能证明新加的原生插件可用吗？还要测什么？"
```

查任务断线用 `tasks`，查账号隔离用 `isolation`，查 APT 验签用 `signing`。省略 `--question` 可只导出资料。导出在本地完成，读取随仓库分发的公开手册。输出使用 UTF-8，按 Pi 的 2048 个 UTF-16 代码单元上限计入问题和末尾换行；超出时会报告多出多少。自动化提交时，把生成的字节直接传给 `submit`。[跨平台提交示例](docs/tasks.zh-CN.md#跨环境交接一份任务)

## 跟一遍任务

1. **选对象。** 客户端列出当前账号名下的设备，再读取所选设备这次启动的 `session`。客户端为新任务生成 `task` UUID。HTTP 的 `session` 指设备服务实例；Pi 进程内匹配一次请求与响应另用 RPC `id`。[Python 客户端](scripts/pi-task.py) · [桌面客户端](desktop/relay.cjs)
2. **提交。** 中继从已认证账号查出设备绑定，向对应设备转发。设备按当前实例内的账号和任务 ID 查重。首次接收返回 HTTP 202，然后为这份任务单独启动 Pi；一台设备同时执行一份，不同设备可并行。同 ID、同原文重试取得已有快照，换原文会冲突。[中继](src/main/java/bridge/rpc/AccountRelay.java) · [任务引擎](src/main/java/bridge/rpc/DeviceTasks.java)
3. **看过程、取结果。** 客户端用 `events?after=N` 读公开文本增量，记住返回的 `next`。较早事件被淘汰时会有 `lost=true`。设备根据助手结束消息和 Pi 的结算事件确定结果；客户端从 `result` 的成功快照读取完整 `text`。关闭观察窗口后任务仍可继续。[任务协议与状态码](docs/tasks.zh-CN.md)
4. **换电脑接手。** 用同一中继、同一账号及原来的 `device / session / task` 查结果；有游标就从原处续读。桌面书签保存标识和游标；任务结果仅在设备 JVM 内存的保留窗口内可查。设备服务重启会产生新实例，旧答案无法靠书签恢复。[桌面恢复流程](desktop/bookmarks.cjs) · [交接命令](docs/tasks.zh-CN.md)

## 按问题选资料、源码和验证

| 要回答的问题 | 先读什么 | 去哪里核实 |
| --- | --- | --- |
| 为什么 stderr 要单独读？同一 Pi 的并发回复如何配对？ | [Linux 管道、文件描述符和 JSONL](docs/guide.zh-CN.md) | 对照 [PiRpcSession](src/main/java/bridge/rpc/PiRpcSession.java) 与 [同会话并发测试](tests/SessionChecks.java)。 |
| 工具取消后是否已经写入？JVM 被杀后谁清理孙进程？ | [工具事件与收据](docs/tool-execution.zh-CN.md) | 工具实验走嵌入式会话。结束事件前断线，去工具端按 `toolCallId` 核对收据；远程文本入口关闭工具。对照 [工具跟踪](src/main/java/bridge/rpc/ToolExecution.java)、[systemd 监督入口](scripts/run-session.sh) 与 [进程树测试](tests/tree_checks.py)。 |
| 两个账号可以用相同的任务 ID 吗？谁决定设备归属？ | [绑定与部署](docs/remote-control.zh-CN.md) · [任务接口](docs/tasks.zh-CN.md) | 对照 [设备入口](src/main/java/bridge/rpc/DeviceEndpoint.java)、[中继的任务应答校验](src/main/java/bridge/rpc/TaskHttp.java) 与 [双账号联测](tests/task_checks.py)。核对两边的片段、最终结果和对方读取被拒三件事。 |
| 客户端断线、切账号或升级后应显示什么？ | [桌面端](docs/desktop.zh-CN.md) · [运行中升级](docs/desktop-upgrade.zh-CN.md) | 从 [桌面主进程](desktop/main.cjs) 看账号切换与书签，再看 [客户端协议单测](desktop/test/relay.test.cjs) 和 [真实 Pi 的断线联测](tests/desktop_pi.py)。 |
| Electron 的 x64 / arm64 预编译件和系统依赖怎么查？ | [双架构与原生依赖](docs/electron-linux.zh-CN.md) 第 2–4 节 | 查 [打包配置及 DEB 依赖](desktop/package.json) 和 [双架构流水线](.github/workflows/linux-desktop.yml)。当前桌面应用未声明 `sharp` 或自定义原生 Node 插件；验收检查包内 Electron ELF、GTK 等系统库和安装后的窗口。手册用 `sharp` 演示将来新增插件时怎样验证它。 |
| 谁签名？怎样证明安装和升级都用了受信的包？ | [APT 签名链](docs/electron-linux.zh-CN.md) 第 5 节 · [私有测试源升级记录](docs/desktop-upgrade.zh-CN.md) | 从 [生成索引和签名](scripts/release/make-apt-repo.sh) 追到 [APT 验收](scripts/release/test-apt.sh)。验证顺序是受信公钥 → 签名的 Release 元数据 → Packages 索引摘要 → DEB 摘要。 |
| 只想学怎么给其他 AI 描述需求、复查或交接？ | [场景手册 PDF](docs/coding-agent-skills.zh-CN.pdf) · [可复制的提示词](docs/coding-agent-prompts.zh-CN.md) | 选一个场景，填入输入、可用环境和验收条件。项目实现、版本和能力边界以 [技术手册](docs/technical-reference.zh-CN.md) 和当前源码为准。 |

## 怎样判断一个结论已经验证

- **账号隔离。** 已在同一 Linux 主机运行两个真实 Pi 进程和离线测试模型，两个账号同时提交同一 UUID，各自读到本账号的片段与答案。另有独立网络命名空间测试。跨物理机、公网延迟和断电恢复仍需在相应设备上验收。[观察值和环境](docs/validation.zh-CN.md)
- **分发和签名。** 两种架构均有原生 runner 的 DEB 新装、打开已安装窗口及在途任务升级记录，升级使用私有 HTTPS 测试源。正式密钥推广是单独的工作流操作，长期软件源地址和信任材料由部署方提供。[双架构实测](docs/desktop-upgrade.zh-CN.md) · [发行配置](docs/desktop.zh-CN.md)
- **复述结果。** 引用历史验证时附上对应记录；报告本次验证时写出环境、用例和实际观察。例如用回环夹具通过客户端测试，可确认提交和重试逻辑；要证明模型真的只执行了一次，还得看双账号联测中的模型调用记录。[历史测试输出与复跑命令](docs/validation.zh-CN.md)

## 先检查当前环境

| 要做的事 | 检查命令 | 检查通过后的操作 |
| --- | --- | --- |
| 从 Windows、macOS 或 Linux 控制已关联的设备 | `python3 scripts/doctor.py --profile client --json` | `python3 scripts/pi-task.py --help` |
| 验证桌面端的账号隔离与书签逻辑 | `python3 scripts/doctor.py --profile desktop-test --json` | `node --test desktop/test/relay.test.cjs` |
| 在 Linux 或 WSL 验证 Java 与 Pi 的管道协议 | `python3 scripts/doctor.py --profile backend-test --json` | `bash verify.sh` |

Windows 原生终端可将 `python3` 换成 `py -3`，也可用已安装的 `python`。无参数运行 `doctor.py` 会列出所有环境，退出码 0 表示报告成功生成。自动化应选择具体的 `--profile`，其退出码 0 表示就绪，1 表示缺少条件；下一步见 JSON 中该项的 `next`。检查只读取本机工具，实际连接中继还需地址和账号。

如果任务涉及后端，请在目标 Linux 或 WSL 终端里重新运行检查。首次运行 `verify.sh` 会下载并校验依赖。完整 Linux 矩阵还要准备 Pi、systemd 用户服务及 cgroup v2。[完整测试条件](docs/technical-reference.zh-CN.md)

## 用一个账号操作任务

用受控环境向客户端提供 `PI_ACCOUNT_CREDENTIAL`。以下命令省略了中继参数，默认连接 `http://127.0.0.1:9000`。跨机器时，在子命令前传 `--relay` 和部署方提供的 HTTPS 地址。账号凭据只传给客户端进程。

1. **选设备。** 运行 `python3 scripts/pi-task.py devices`，从返回的 JSON 里选本账号的设备。
2. **提交后交给其他客户端。** 运行 `python3 scripts/pi-task.py --device DEVICE submit`，从标准输入送入 UTF-8 任务文本并结束输入。保存成功响应中的 `device`、`session` 和 `task`，同时记下使用的中继。提交确认后命令立即返回。
3. **在另一环境接手。** 连接同一中继并配置同一账号，运行 `python3 scripts/pi-task.py --device DEVICE result SESSION TASK` 读取一次状态与结果。需要持续看进度时，使用 `watch SESSION TASK --after N`，其中 `N` 是上次读到的事件序号，首次可用 0。
4. **处理提交断线。** 从标准错误找回提交前记录的实例和任务 ID，先取结果。需要重试时，将同一份原文原样送给 `submit --session SESSION --task TASK`。换行也属于原文。需要取消时使用 `cancel SESSION TASK`，再读结果确认终态。[任务状态、退出码与重试](docs/tasks.zh-CN.md)

## 按改动选择验证

- Python 客户端及环境检查：`python3 -m unittest discover -s tests -p "test_*.py" -v`。使用本机回环夹具，无需真实账号。
- Java 桥接器：从 `src/main/java/bridge/rpc/` 和 `verify.sh` 开始。双账号联测先运行 `bash build.sh`，再运行 `python3 tests/task_checks.py "$(command -v pi)"`。
- 桌面和打包：`desktop/` 是 Electron 控制端。协议单测可直接用表中命令运行；启动窗口或打包需在该目录 `npm ci`。查看 DEB、APT 签名、原生依赖与架构差异时使用已有发行手册。[发行手册](docs/electron-linux.zh-CN.md)
