# Pipe RPC Bridge

运行于 Linux 的 Pi stdio RPC Java 客户端。

通过 Java 启动 Pi 子进程，读取会话状态和消息记录，并验证进程正常退出。客户端分离诊断日志和 JSONL 响应，为通信设置运行时限。

[English](README.md) | 中文

[快速开始](#快速开始) · [验证范围](#验证范围) · [完整技术指南](docs/guide.zh-CN.md)

![Java 通过 stdin 发送命令，从 stdout 读取响应与事件，另用线程持续读取 stderr](docs/images/stdio-flow.png)

## 快速开始

使用 Linux 或 WSL，准备 JDK 17 或以上版本、Bash、`curl` 和 GNU coreutils。执行测试夹具时需要 Python 3.7 或以上版本。首次构建从 Maven Central 下载并校验 Jackson JAR。

```bash
bash verify.sh
```

如果 `PATH` 中已有 Pi，可传入可执行文件路径以验证真实子进程。脚本使用独立的 Pi 配置目录，启用 `--no-session` 和 `--offline`，只发送 `get_state` 与 `get_messages`。

```bash
bash verify.sh "$(command -v pi)"
```

也可以用 Node.js 22.19 或以上版本，将已验证的 Pi 版本安装到独立目录。

```bash
pi_prefix=$(mktemp -d)
npm install --prefix "$pi_prefix" --ignore-scripts @earendil-works/pi-coding-agent@1.6.1
bash verify.sh "$pi_prefix/node_modules/.bin/pi"
```

npm 安装的环境要求见 [Pi 包清单](https://github.com/earendil-works/pi/blob/v1.6.1/packages/coding-agent/package.json)。

## 验证范围

脚本运行 20 个子进程场景和 3 个入口检查。Linux 测试夹具覆盖 UTF-8 跨次写入、CRLF 分帧、事件穿插、损坏或截断的消息、响应字段校验和进程退出。部分夹具在响应前大量写入 stderr，或在超时后忽略终止信号。脚本核对退出码、预期输出以及直接子进程的回收结果。

真实 Pi 1.6.1 联调在 WSL Ubuntu 中查询新建会话，验证会话空闲、消息列表为空和进程正常退出。多调用方并发、真实模型任务与宿主异常退出的验证条件见[验证边界与部署场景](docs/guide.zh-CN.md#验证边界与部署场景)。

## 代码入口

- [Java 客户端](src/main/java/bridge/rpc/PipeRpcBridge.java) 启动子进程，收发并匹配响应，处理退出。
- [Python 测试夹具](worker.py) 支持两个状态查询，并模拟 I/O 和进程故障。
- [完整技术指南](docs/guide.zh-CN.md) 记录 Linux 管道、Pi RPC 协议、运行排障和部署边界。

客户端串行发送请求，并负责直接子进程的生命周期。上游协议见 [Pi RPC 参考](https://github.com/earendil-works/pi/blob/v1.6.1/packages/coding-agent/docs/rpc.md)。
