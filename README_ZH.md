# Pipe RPC Bridge

运行于 Linux 的 Pi stdio RPC Java 客户端。

通过 Java 启动 Pi 子进程，读取会话状态和消息记录，并验证进程正常退出。客户端分离诊断日志和 JSONL 响应，为通信设置运行时限。

[English](README.md) | 中文

[快速开始](#快速开始) · [验证范围](#验证范围) · [完整技术指南](docs/guide.zh-CN.md)

![Java 写入 Pi stdin，从 stdout 读取 JSONL，将 stderr 重定向到临时文件](docs/images/stdio-flow.png)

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

脚本覆盖九个夹具场景，包括事件穿插、大量 stderr、关闭输入后继续输出、请求超时、提前退出、stdout 格式错误、响应 ID 不匹配和 RPC 失败。每项同时检查直接子进程已退出。真实 Pi 1.6.1 验证会话空闲、消息列表为空和正常退出。

## 代码入口

- [Java 客户端](src/main/java/bridge/rpc/PipeRpcBridge.java) 启动子进程，收发并匹配响应，处理退出。
- [Python 测试夹具](worker.py) 支持两个状态查询，并模拟 I/O 和进程故障。
- [完整技术指南](docs/guide.zh-CN.md) 记录 Linux 管道、Pi RPC 协议、运行排障和部署边界。

客户端串行发送请求，并负责直接子进程的生命周期。上游协议见 [Pi RPC 参考](https://github.com/earendil-works/pi/blob/v1.6.1/packages/coding-agent/docs/rpc.md)。
