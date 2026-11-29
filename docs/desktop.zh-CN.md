# 在桌面上使用 Pi

安装并运行 `pipe-rpc-desktop`，输入中继的 HTTPS 根地址和已配发的**账号**凭据。本机开发可填 `http://127.0.0.1:9000`。连接后选择设备，写一段文本并提交。进度按序号续读，任务完成后显示完整结果。取消后等到任务显示最终状态再判断是否已停止。[设备部署](remote-control.zh-CN.md) · [任务协议](tasks.zh-CN.md)

账号凭据只在应用进程内使用。退出账号会清空当前界面，中止该账号的在途请求。本机按中继与账号凭据分别记录最近任务的设备、设备实例、任务 ID 和游标。关闭窗口后，设备仍继续执行；重新打开并使用同一凭据连接可从保存点继续观察。较早进度过期时请读最终结果。设备重启、任务淘汰或凭据轮换可能让旧进度无法继续。桌面程序只负责控制。JVM、Pi、兼容的 Node 和进程监督服务安装在执行设备。[任务保留规则](tasks.zh-CN.md)

## 用手册给 AI 提问

桌面端 0.1.3 随安装包附带中文技术手册和 12 个主题。给其他 AI 提问时，可在登录页点“离线查阅手册”，例如选择「Linux 包的签名、安装与升级」，输入“密钥怎样一路验证到 DEB？”。展开完整预览，在预览框内全选并复制。离线查阅可在没有账号、中继或源码的电脑上使用。

给自己的 Pi 设备提问时，先登录、选设备，再从任务表单选主题。只选主题会发送原文章节；填写问题会将它附在章节之后。按剩余长度调整问题，再点“发送任务”。限制为 2048 个 UTF-16 代码单元，部分表情占两个。选择自由文本时仍可直接发送原来的问题。桌面端和 Python 工具共用[主题目录](project-topics.json)和[手册原文](technical-reference.zh-CN.md)。

![桌面端离线查阅 APT 签名章节，附上问题并预览原文](images/handbook-offline.png)

## 从源码运行

使用 Node 24 和 npm。从仓库根目录运行以下命令，随后在显示窗口的环境中使用应用。开发机需要能下载锁定的 Electron 二进制。

```bash
cd desktop
npm ci
npm test
npm start
```

Linux 两个原生作业分别运行下列命令。DEB 输出在各自的 `desktop/dist/`。包名为 `pipe-rpc-desktop`。控制端当前没有自定义原生 Node 插件；实际验收对象包括包内 Electron ELF 和系统运行库。

```bash
# 在 x64 作业、desktop 目录
npm exec -- electron-builder --linux deb --x64 --publish never
# 在单独的 arm64 作业、desktop 目录，先独立执行 npm ci
npm exec -- electron-builder --linux deb --arm64 --publish never
```

## APT 发行与信任

私有源流水线以 0.1.2 为基线，验收双架构升级至 0.1.3。测试让两个账号各自运行 Pi，检查一个窗口重启后能否续看、另一个窗口能否继续取得自己的结果。[在途任务升级步骤与历次记录](desktop-upgrade.zh-CN.md)

从 Electron 上游预编译件到包内 ELF、系统依赖和仓库签名的完整示例见[双架构 Linux 发行指南](electron-linux.zh-CN.md)。

`Linux desktop` 工作流先分别构建两个 DEB，再汇总到一个 APT 快照。安装作业在各自架构从 `Signed-By` 限定的源安装，检查主程序 ELF，以普通用户加载实际窗口再卸载。工作流产物保留 7 天。默认分支推送和相关 PR 使用临时练习密钥，每次的指纹可能不同。只有独立的发行密钥适合给长期用户建立信任。[工作流](../.github/workflows/linux-desktop.yml)

正式签名由维护者在 main 上手动选择 `release`。流程先用临时钥生成测试快照，通过两种架构的新装和在途升级，再进入受保护的 `desktop-release` 环境。从验收过的归档中取出同一对 DEB 原样签成正式快照。测试与正式工件分别叫 `apt-test` 和 `apt-release`。

| 发行环境配置 | 作用 |
| --- | --- |
| `APT_SIGNING_KEY_B64`、`APT_SIGNING_PASSPHRASE` | secret，签名材料由临时 GnuPG 目录读取；有口令的密钥另配口令。 |
| `APT_SIGNING_FINGERPRINT` | 通过独立渠道核对的完整主密钥指纹。 |
| `APT_PUBLISHED_ORIGIN`、`APT_PUBLISHED_INRELEASE_SHA256` | 已发布软件源的 HTTPS 根地址和上一个已发布 `InRelease` 的 SHA-256。首次建立源时显式设置摘要变量为 `INITIAL`，流程还会确认源上没有已发布索引。 |
| `APT_VALID_DAYS` | 已签索引有效天数，范围 1–365。CI 测试索引为 2 天，正式环境默认 30 天，单独运行脚本默认 7 天。请在过期前刷新索引。 |

环境应限制受信分支和审批。将上次正式版本的两个架构分别与待发布包比较，拒绝降级或同版本换字节。部署正式快照后，把实际部署的 `InRelease` 摘要记入受保护环境，供下一次比对。[生成和校验索引](../scripts/release/make-apt-repo.sh) · [发行流水线](../.github/workflows/linux-desktop.yml)

维护者把审查通过的正式快照部署到受控 HTTPS 软件源，再从独立渠道提供可信指纹和公钥。客户端将核对的公钥放入 `/etc/apt/keyrings/pipe-rpc.gpg`，赋予系统读取权限，并在 `/etc/apt/sources.list.d/pipe-rpc.sources` 中指定该公钥。以下域名是占位符。签名动作只生成快照，运行本工作流本身不会提供公网 APT 地址。

```text
Types: deb
URIs: https://packages.example.invalid/pipe/
Suites: stable
Components: main
Signed-By: /etc/apt/keyrings/pipe-rpc.gpg
```

运行 `sudo apt-get --error-on=any update`、`apt-cache policy pipe-rpc-desktop` 核对候选版本和来源，再执行 `sudo apt-get install pipe-rpc-desktop`。后续升级前后使用 `dpkg-query -W pipe-rpc-desktop` 对比版本。[APT 验签](https://manpages.debian.org/stable/apt/apt-secure.8.en.html)

## 复跑验证

- 桌面协议和恢复点测试：在 `desktop/` 运行 `npm test`。
- 真实窗口联测：在有图形会话的机器上，从 `desktop/` 运行 `npm run test:ui`。Playwright 启动两个独立的 Electron 用户目录，通过本地测试中继并发发任务，并在请求悬置时切换账号。
- 桌面客户端协议接入真实 Pi：在 Linux 安装 Pi 1.6.1 和兼容的 Node，执行 `bash build.sh`，再从仓库根目录运行 `python3 tests/desktop_pi.py "$(command -v pi)"`。使用两个本地 Pi 进程和离线算术模型，检查同一 UUID、客户端重连续读和取消隔离。
- APT 实验：在装有 APT 工具、GnuPG、Python 3、dpkg 工具和 Bash 的 Linux 环境中运行 `bash scripts/release/test-apt.sh`。实验以两个架构、两个版本的纯文本测试包验证签名、下载及升级选择。
- 安装后的离线窗口检查：在已配置图形会话中执行 `pipe-rpc-desktop --smoke-test`，成功输出 `PASS desktop window rendered` 并退出。

## 2026 年 11 月 29 日验收记录

| 环境与入口 | 观察结果 |
| --- | --- |
| Node，`npm test` | 6 项通过，覆盖切换账号后迟到的应答、任务归属、游标淘汰、恢复点保存、确认丢失后以原 UUID 与原文重试，以及 HTTP 状态和重定向处理。 |
| Windows x64，Electron 45.3.2、Playwright 1.62.1，本地模拟中继 | 两个独立的真实 Electron 窗口同时提交不同文本，各自显示匹配的执行片段和最终答案。旧账号请求仍悬置时切换账号，迟到应答没有污染新账号的任务。两项通过。README 截图来自该次窗口验收。 |
| Ubuntu 24.04.3 WSL2，Java 中继、两个设备 JVM、两个 Pi 1.6.1，`tests/desktop_pi.py` | 两个 RelayClient 用相同任务 UUID 提交不同输入，各自收到第一段进度。断开 A 的事件响应连接后，B 取得 274。A 用原账号重连，从原游标补齐后续文本并取得 42。两个 Pi 各处理自己的输入一次。第二轮取消 A，B 的进度与结果仍完整。两轮使用本地算术模型。[详细观察值](validation.zh-CN.md) |
| Ubuntu 24.04.3 WSL2、APT 2.8.4，`scripts/release/test-apt.sh` | 8 项通过。两个版本、两种架构标记共四份纯文本 DEB 均能从签名源下载。APT 为两种架构正确规划 1.0.0 到 1.1.0 的模拟升级。改动签名元数据报 BADSIG，改动等长包内容报 Hash Sum mismatch，退出码均为 100。 |
| GitHub 原生 Ubuntu 24.04 x64 和 arm64，[首次双架构验收](https://github.com/cloudwallker/pipe-rpc-bridge/actions/runs/46228501157) | 两个构建、一个签名汇总、两个安装作业均成功。各自从签名源安装 DEB，核对 ELF，启动已安装的窗口，最后卸载。 |
| GitHub 原生 Ubuntu 24.04 x64 和 arm64，提交 `c8d293a`，[最终成品验收](https://github.com/cloudwallker/pipe-rpc-bridge/actions/runs/46229022443) | 两个原生构建、签名汇总、两个安装作业全部通过。两个平台分别从签名 APT 源安装修正依赖后的 DEB，检查 ELF 并启动窗口。每个平台再以两个独立用户目录启动已安装的程序，确认从 `app.asar` 加载，接入测试中继，同时提交不同任务，核对进度、结果与切号时的迟到应答，最后成功卸载。 |

从 ELF 和最小系统环境进一步核对，桌面包需要 `libgbm.so.1` 与 `libasound.so.2`。DEB 已显式声明 `libgbm1` 与 `libasound2t64 | libasound2`。终端版服务器和完整桌面的预装库不同，应以实际包的 Depends 和目标发行版为准。安装验收还会通过两个安装后的真实窗口执行账号隔离和切号检查。

在本地以含这两项运行库声明的 Electron 0.1.0 成品重复签名和下载，两个架构的包都通过 APT 验证。改动签名正文和等长改动包文件分别得到 `BADSIG`、`Hash Sum mismatch`，退出码均为 100。从最终 amd64 DEB 解包后，普通用户在 WSLg 中用两个真实窗口连接模拟中继，执行进度、结果和切号测试均通过；两个实例都从 `app.asar` 加载。对本地交叉构建的 arm64 文件使用 `readelf` 核对了 AArch64 架构。

两个物理网络之间的连接、设备休眠恢复、真实模型供应商联网以及正式软件源交付需在目标部署环境验收。既有 Java/Pi 的 83 项历史记录另见[后端验证](validation.zh-CN.md)。
