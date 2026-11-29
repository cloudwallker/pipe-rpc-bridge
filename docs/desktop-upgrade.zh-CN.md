# 在任务执行期间升级 Linux 桌面端

## 0.1.2 到 0.1.3

双架构作业从已验证的 [0.1.2 源码](https://github.com/cloudwallker/pipe-rpc-bridge/tree/6f35bc9f4cb2a0a4a381b8fdc6b67b3a5914f44b)构建旧包，与 0.1.3 候选包分别生成测试签名快照。新装作业打开已安装的真实窗口，检查离线手册、预览和发送；升级作业从旧版发起两份任务，升级后核对续读游标及最终结果。[安装窗口测试](../tests/desktop-ui.cjs) · [在途升级测试](../tests/desktop-upgrade.cjs) · [双架构工作流](../.github/workflows/linux-desktop.yml)

提交 [48110b4](https://github.com/cloudwallker/pipe-rpc-bridge/commit/48110b47be46de5712a131c7c9b5be65b76f67fa) 的两个原生架构均通过测试签名源的新装和在途升级。新装后的窗口可在登录前打开手册、预览正文；测试中继收到零个请求。登录后，完整正文长 2048 个 UTF-16 单元时可发送；多一个单元时，窗口保留问题并阻止提交。首次提交遇到 504，再次提交仍使用原 ID 和原文；等待期间编辑的下一份草稿得以保留。两架构的升级作业另行核对原任务的游标和结果。[完整工作流](https://github.com/cloudwallker/pipe-rpc-bridge/actions/runs/46286018362)

| 平台 | 签名源新装及窗口测试 | 两份任务执行中升级 |
| --- | --- | --- |
| x64（amd64） | [安装作业](https://github.com/cloudwallker/pipe-rpc-bridge/actions/runs/46286018362/job/141419911503) | [升级作业](https://github.com/cloudwallker/pipe-rpc-bridge/actions/runs/46286018362/job/141419911539) |
| ARM64 | [安装作业](https://github.com/cloudwallker/pipe-rpc-bridge/actions/runs/46286018362/job/141419911551) | [升级作业](https://github.com/cloudwallker/pipe-rpc-bridge/actions/runs/46286018362/job/141419911488) |

在这次工作流的 Artifacts 区域可取得测试用的 `desktop-deb-amd64`、`desktop-deb-arm64` 和 `apt-test`。工件保留 7 天。此次执行使用临时测试密钥，正式签名推广按工作流条件跳过。[签名归档](https://github.com/cloudwallker/pipe-rpc-bridge/actions/runs/46286018362/job/141419677239)

## 0.1.2 历史验收

0.1.2 验收时，流水线从已验收的 [0.1.1 源码](https://github.com/cloudwallker/pipe-rpc-bridge/tree/c448dbe498b8548c9459a968f3c7df058f8510b0)构建基线，使用临时签名密钥生成 0.1.1 和 0.1.2 两份快照。改动原因及桌面故障回归见[复查和修复记录](code-review-2026-11-29.zh-CN.md)。

[签名归档作业](https://github.com/cloudwallker/pipe-rpc-bridge/actions/runs/46234528998/job/141258364432)使用独立 APT 状态从索引下载了两个 0.1.2 包。下表给出本次私有测试工件的校验值。

| 文件 | SHA-256 |
| --- | --- |
| `pipe-rpc-desktop_0.1.2_amd64.deb` | `a631f7a5cbc72316e16a80172a4a68d190d61f8109002ae19ddfcdb8a18e99d1` |
| `pipe-rpc-desktop_0.1.2_arm64.deb` | `b73358be7f00fc866a1e791c0a8bacf27eb93d93ad78f616134f26edea3307e7` |

**0.1.2 验收结果。** 两种架构均从签名源完成安装、真实窗口回归、在两份 Pi 任务运行期间升级，以及卸载。新装窗口检查包括 504 回执后的原 ID 查证和重提、第二次提交返回 429 时原任务继续观察、书签恢复后终态文本只显示一次。升级时 A 的新窗口续读并拿到 42，B 的原进程拿到 274。私有测试模式共运行 7 个作业，均成功；正式推广作业按条件跳过。

| 原生架构 | 新装与窗口回归 | 从 0.1.1 到 0.1.2 的在途升级 |
| --- | --- | --- |
| amd64 | [安装作业](https://github.com/cloudwallker/pipe-rpc-bridge/actions/runs/46234528998/job/141258551943) | [升级作业](https://github.com/cloudwallker/pipe-rpc-bridge/actions/runs/46234528998/job/141258551908) |
| arm64 | [安装作业](https://github.com/cloudwallker/pipe-rpc-bridge/actions/runs/46234528998/job/141258551964) | [升级作业](https://github.com/cloudwallker/pipe-rpc-bridge/actions/runs/46234528998/job/141258551890) |

## 0.1.0 至 0.1.1 历史验收

要验证的是用户看得到的结果。账号 A 在旧版桌面已经看到第一段进度，退出并升级后，用原账号重新连接，能否从上次的位置看完同一份任务？同时，账号 B 的旧窗口能否继续工作？本次以桌面包 0.1.0 和 0.1.1、两套独立账号和设备为例。

## 实际结果

2026 年 11 月 29 日，提交 `c448dbe` 的 7 个作业全部通过。两个原生 Ubuntu 24.04 runner 分别构建、验签和安装。各自测试时，A 关闭旧版，APT 实际把安装包从 0.1.0 升到 0.1.1，随后 A 以新版进程重新连接；B 始终使用原进程。最后均成功卸载。[完整运行记录](https://github.com/cloudwallker/pipe-rpc-bridge/actions/runs/46230816246)

| 架构 | A 恢复后 | B 持续运行 | 派发次数 |
| --- | --- | --- | --- |
| [amd64 作业](https://github.com/cloudwallker/pipe-rpc-bridge/actions/runs/46230816246/job/141246959808) | 设备、实例、任务 ID 和原游标匹配，续读得到 42 | 原进程取得完整进度和 274 | 两个设备各 1 次 |
| [arm64 作业](https://github.com/cloudwallker/pipe-rpc-bridge/actions/runs/46230816246/job/141246959819) | 设备、实例、任务 ID 和原游标匹配，续读得到 42 | 原进程取得完整进度和 274 | 两个设备各 1 次 |

签名作业也从私有 HTTPS 测试源下载了 0.1.1 两个成品，并比较索引与内容。错误 CA、错误主机名和错误 APT 签名公钥三项分别报证书颁发者未知、名称不匹配和 `NO_PUBKEY`，APT 各以 100 退出。测试源使用本次运行的临时密钥。这里的“两个设备”是同一 runner 上隔离运行的两个设备进程，实际跨物理网络的行为需要另行验收。[签名与 HTTPS 日志](https://github.com/cloudwallker/pipe-rpc-bridge/actions/runs/46230816246/job/141246773564)

## 测试源和运行环境

0.1.0 从已经验收过的提交 `c8d293a5d4eb25e3630fb670cd185388e26a0a40` 原生构建。0.1.1 读取当前应用及锁文件的版本。两个版本的 DEB 分别进入各自的 APT 快照，两份 `InRelease` 由本次运行的同一把临时仓库密钥签署。每台升级测试机只连接自己的回环 HTTPS 地址。在该地址依次提供旧索引、新索引，APT 配置和受信公钥在升级前后保持一致。[构建与签名配置](../.github/workflows/linux-desktop.yml) · [升级用的软件源配置](../scripts/release/test-desktop-upgrade.sh)

每个架构运行两个真实的 Electron 窗口、Java 账号中继、两个独立设备 JVM 和 Pi 1.6.1 进程。Pi 使用本地算术模型，能产生可逐字核对的公开进度和答案。两个账号使用独立用户目录和设备凭据。运行包管理器需要临时测试机上的管理员权限，桌面进程以普通用户启动。[设备夹具](../tests/desktop_pi.py) · [模型夹具](../tests/task_model.ts)

## 从旧版窗口到新版结果

| 步骤 | 执行和判定 |
| --- | --- |
| 1．安装旧版 | APT 从 HTTPS 测试源安装 0.1.0。测试读取实际包版本和架构，在两个用户目录打开应用，并确认窗口从安装目录的 `app.asar` 加载。 |
| 2．生成在途任务 | A 和 B 分别给自己设备上的 Pi 发一道带独立标记的算式。两个窗口都显示“执行中”，都有独有的文本前缀，恢复文件里的游标与真实设备的事件页一致。 |
| 3．退出 A 并升级 | 预先用 APT 下载经验证的候选包，缩短模型等待安装的时间。在 A 收到首段进度、其旧进程退出后，才执行实际的 `apt-get --only-upgrade`。通过 `dpkg-query` 确认已安装 0.1.1。 |
| 4．检查 B | 保持 B 的原进程和窗口，释放该设备的模型执行。原窗口取得完整进度和答案 274，同时核对进程 ID。 |
| 5．重新打开 A | 用同一用户目录启动 0.1.1，确认应用报告的新版本并重新输入原凭据。核对设备、会话、任务 ID 和恢复游标；窗口从原游标后续读。 |
| 6．核对结果 | 释放 A 的模型，拼接升级前后的公开文本并与最终答案 42 逐字对照。两个设备的模型调用记录各只有一次相应的输入。测试结束后卸载桌面包。 |

这里升级的是控制电脑上的 Electron。运行 Pi 的设备服务在整个过程中保持启动。设备服务本身若重启，旧任务的内存记录会失效。[窗口及任务断言](../tests/desktop-upgrade.cjs) · [设备保留规则](tasks.zh-CN.md)

## 如何定位验签失败

HTTPS 检查当前连接是否到达受信的服务器。APT 用此软件源的 `Signed-By` 公钥验证仓库索引，再沿着索引里的摘要校验 DEB。客户端需要同时通过两项信任检查。下面的负例从全新 APT 状态开始，每次只替换一项。[APT 的 HTTPS 配置](https://manpages.debian.org/bookworm/apt/apt-transport-https.1.en.html) · [Debian 仓库签名](https://manpages.debian.org/stable/apt/apt-secure.8.en.html)

| 测试条件 | 客户端观察 |
| --- | --- |
| 正确 CA、与证书匹配的地址、正确的 APT 签名公钥 | 下载 amd64、arm64 两个 DEB；核对候选版本、包内架构、大小及 SHA-256。 |
| 只换成另一个 CA | TLS 检查证书链失败。 |
| 信任正确 CA，把访问主机名改为证书未覆盖的名称 | TLS 主机名校验失败。 |
| TLS 正常，只把 Signed-By 换成无关的仓库公钥 | 软件源签名验证报缺少发布者公钥。 |

要在已有快照上复跑上述信任检查，把核对过的测试仓库完整指纹放入 `EXPECTED_PRIMARY_FPR`，将 `SNAPSHOT` 指向含 `publisher.gpg`、`dists/` 和 `pool/` 的目录，再按包的实际版本设置 `VERSION`。命令在 Linux 普通用户的临时目录中创建隔离的 APT 状态和 HTTPS 服务。

```bash
python3 tests/apt_https.py verify "$SNAPSHOT" "$SNAPSHOT/publisher.gpg" \
  "$EXPECTED_PRIMARY_FPR" pipe-rpc-desktop "$VERSION"
```

完整升级演练从仓库的 **Linux desktop** 工作流进入，选择测试签名模式 `test`。原生架构 runner 会重建两个版本，完成签名、下载、安装和窗口检查。查看 `archive` 作业中的 HTTPS 检查，以及两个 `upgrade` 作业中的版本、进度续读与卸载结果。这个测试会安装和卸载软件，复跑时使用可还原的测试机。[HTTPS 验收入口](../tests/apt_https.py) · [工作流](../.github/workflows/linux-desktop.yml)

## 实测排错：签名正确，候选版本却停在旧版

首次运行时，两个架构都装好了 0.1.0。切到新快照后，APT 成功下载新版 `InRelease`，`apt-get update` 的退出码也是 0，但没有再次下载 `Packages`；`apt-cache policy pipe-rpc-desktop` 的 Installed 和 Candidate 均为 0.1.0。此时任务尚未提交。检查发布顺序发现，工作流先生成了新版快照，再生成旧版快照，导致新版签名正文中的 `Date` 早于客户端已经接受的旧版。[首次运行记录](https://github.com/cloudwallker/pipe-rpc-bridge/actions/runs/46230208479)

在 Ubuntu 的 APT 2.8.4 上保持 HTTPS 地址、仓库公钥和包内容相同，使用独立客户端状态重现实验。新版索引时间比旧版早 3 秒时，候选停在 0.1.0；新版时间晚 3 秒时，APT 重新读取两种架构的包索引，候选变为 0.1.1。修复后先生成旧版，随后生成新版，并断言两份已签 `InRelease` 中的日期严格递增。以后排查类似情况，三个观察值应一起看：是否下载了包索引、候选版本是什么、两份签名正文的日期顺序如何。
