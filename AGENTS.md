# 仓库操作指南

从仓库根目录开始。控制端使用 Python 标准库访问已有的账号中继，设备端由 Linux 上的 Java 服务启动 Pi。编译和测试只需按本次任务选择对应环境。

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
