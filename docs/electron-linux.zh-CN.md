# Electron 在 Linux 上的双架构分发与软件包签名

同一份应用源码要交付给两种 CPU 的用户。本文从上游预编译件的选择开始，沿着实际产物讲到原生依赖检查、打包、签名和目标系统验收。主线使用 Debian/Ubuntu 与 electron-builder v26。本仓库的桌面包验证 Electron 运行时、系统共享库及安装后的窗口；下文以 `sharp` 说明未来引入原生插件时该多验哪一步。查当前依赖看[桌面打包配置](../desktop/package.json)，查双架构升级结果看[验收记录](desktop-upgrade.zh-CN.md)。

## 1. 一次发布会产生什么

假设桌面应用叫 `desk-demo`，版本是 1.0.0。它能给关联电脑上的 Pi 发文本任务，也能为本地选择的图片生成缩略图。现在要让使用 Intel/AMD 笔记本和 ARM64 工作站的两位 Ubuntu 用户都能安装它。

Electron 自带 Chromium 和 Node.js。最终交付的应用要带适配用户 CPU 的 Electron 运行时。JS、HTML、CSS 大多能复用；生成缩略图的原生插件、随包附送的小程序以及运行时本身都要按目标检查。以下文件名用于说明哪个团队提供哪一层产物。

| 哪一层 | 提供者 | 用途 |
| --- | --- | --- |
| Electron 运行时 ZIP | Electron 项目 | 如 electron-v40.0.0-linux-x64.zip 与 electron-v40.0.0-linux-arm64.zip。打包器选取目标版本，用户无需另外安装 Electron。 |
| 原生模块的预编译件 | 各依赖的维护者 | 例如 sharp 的 Node 插件及其使用的 libvips。安装依赖时选择目标架构与 libc 对应的文件。 |
| 应用安装包 | 应用发布团队 | 如 desk-demo_1.0.0_amd64.deb 与 desk-demo_1.0.0_arm64.deb。两份包可来自同一 Git 提交。 |

在包内，Electron 可从 `resources/app.asar` 加载应用代码。ASAR 是归档格式；它既不会转换 CPU 指令，也不承担软件来源认证。桌面端只通过网络调用远端 Pi 时，远端的 JVM 和 Pi 由目标设备管理。若桌面端还要在本机启动 Java 后端，就要把本地 JRE、JNI 库和 helper 纳入这次发行的依赖盘点。

[Electron 应用打包](https://www.electronjs.org/docs/latest/tutorial/application-distribution) · [Electron v40.0.0 官方运行时清单](https://github.com/electron/electron/releases/expanded_assets/v40.0.0) · [ASAR 的文件访问限制](https://www.electronjs.org/docs/latest/tutorial/asar-archives)

## 2. 从同一提交构建两种架构

| 查看位置 | Intel / AMD 64 位 | ARM 64 位 |
| --- | --- | --- |
| Electron / Node 的 process.arch | x64 | arm64 |
| Linux 的 uname -m | x86_64 | aarch64 |
| Debian 包的 Architecture | amd64 | arm64 |
| RPM 常用架构名称 | x86_64 | aarch64 |

建议第一次实践用两个原生 Linux 构建环境，分别检出相同提交，各自在干净目录执行安装和构建。锁文件规定依赖版本，而安装脚本可能根据当前平台下载或编译不同的二进制文件。两个环境独立安装可以避免直接复用错误的 `node_modules`。

下面以已有 Electron 项目为前提。仓库中已锁定 Electron 和 electron-builder v26，有可用入口、`package-lock.json`、应用版本和 DEB 维护者信息。使用 Vite、TypeScript 等工具的项目，还要在打包前执行项目原有的前端构建命令。

```
# x64 Linux 构建任务
npm ci
npx electron-builder --linux deb --x64 --publish never

# arm64 Linux 构建任务，另一份干净工作目录
npm ci
npx electron-builder --linux deb --arm64 --publish never
```

`--linux deb` 选 Linux 的 DEB 格式，`--x64` 或 `--arm64` 选目标 CPU，`--publish never` 只生成本地产物。项目如使用 `"postinstall": "electron-builder install-app-deps"`，安装后会按项目的 Electron 配置处理相应原生依赖。CI 汇总成品时，保留架构名、应用版本、源码提交和完整 SHA-256。

在 x64 主机下载 ARM64 Electron 运行时并不困难。真正决定交叉构建是否可行的，是所有依赖有没有目标预编译件，以及需要编译或执行目标程序的步骤能否正确完成。若必须源码编译，就还要考虑交叉编译器、目标头文件和目标库。最终应在承诺支持的目标桌面环境验收。

[electron-builder v26 架构文档](https://www.electron.build/v26/docs/architecture/) · [Electron 原生 Node 模块](https://www.electronjs.org/docs/latest/tutorial/using-native-node-modules)

## 3. 平台原生依赖如何匹配

**ABI 是已经编译好的两个组件互相调用时遵守的二进制约定。** 两个文件都写着“Linux 64 位”，不能说明 CPU 指令集、Node 模块 ABI 和系统库版本都兼容。下面按应用运行时实际遇到的对象排查。

| 对象 | 谁需要它 | 重点核对 |
| --- | --- | --- |
| Python、make、C/C++ 编译器、开发头文件 | 从源码编译插件的构建机 | node-gyp 所用工具链和头文件是否匹配目标；若有兼容预编译件，通常可以直接使用。 |
| .node 原生插件 | Electron 中加载模块的进程 | CPU、操作系统及运行时 ABI。直接使用 V8/Node C++ 接口时注意 Electron ABI；仅依赖稳定 Node-API 的模块可跨支持相应版本的运行时复用。 |
| .so 共享库和系统运行库 | 用户机器上的动态加载器 | 检查插件及其间接依赖。注意 glibc 和 musl、最低 glibc 版本，以及 GTK、NSS、X11 等实际依赖。 |
| 本机子进程或 helper | 需要启动外部程序的应用 | 程序格式、CPU、执行权限与实际磁盘路径。可用 extraResources 放在 ASAR 外，通过 process.resourcesPath 定位。 |

例如点击“生成缩略图”才加载 `sharp`。主窗口打开，只能证明 Electron 和界面已能启动。验收时还要让**安装后的应用**真正生成一次图片。下面的逻辑可以放在主进程的诊断入口中，用内存数据触发插件加载及 libvips 编码。

```
const sharp = require('sharp')

async function verifyImagePlugin() {
  const png = await sharp({
    create: { width: 8, height: 8, channels: 3, background: '#26704e' }
  }).png().toBuffer()
  const meta = await sharp(png).metadata()
  if (meta.format !== 'png' || meta.width !== 8 || meta.height !== 8) {
    throw new Error('PNG verification failed')
  }
  console.log(process.arch, process.versions.electron, process.versions.modules)
}
```

由诊断入口调用 `await verifyImagePlugin()`。生产使用的插件要列入运行依赖并实际进入包。可同时记录 `process.versions.napi`；这表示当前运行时支持的 Node-API 版本，并不能单独证明任意插件都兼容。

[sharp 的原生平台矩阵](https://sharp.pixelplumbing.com/install/) · [Electron 原生 Node 模块](https://www.electronjs.org/docs/latest/tutorial/using-native-node-modules) · [Node-API 的 ABI 保证](https://nodejs.org/api/n-api.html#implications-of-abi-stability) · [electron-builder 资源配置](https://www.electron.build/v26/docs/contents/)

## 4. 从包内文件定位启动故障

先看 DEB 标签，再看包里的可执行文件。对可信的自产包，可在临时目录解包，不必为了检查架构先把应用装进系统。

```
deb=./dist/desk-demo_1.0.0_arm64.deb   # 换成实际文件名
dpkg-deb -f "$deb" Package Version Architecture Depends
stage=$(mktemp -d)
dpkg-deb -x "$deb" "$stage"
find "$stage" -type f \( -name '*.node' -o -name '*.so*' \) -exec file {} +

# elf 取包内真实的 Electron 主程序、插件或 helper 路径
readelf -h "$elf" | grep Machine
readelf -d "$elf" | grep NEEDED
```

ARM64 ELF 的 `Machine` 通常为 `AArch64`。`NEEDED` 列出该文件声明的直接动态依赖；系统里的路径、间接依赖和最低符号版本还需结合目标系统判断。若找不到插件，检查 ASAR 内容、`app.asar.unpacked` 以及安装后的资源目录。

| 现象 | 最先查什么 |
| --- | --- |
| 包管理器报告架构不适用 | 对照 dpkg --print-architecture 与包的 Architecture。 |
| 启动 helper 时出现 Exec format error | 用 file、readelf -h 查这个 helper 本身的格式与 CPU；同时检查脚本解释器。 |
| 报 NODE_MODULE_VERSION 不同 | 记录打包后主进程的 ABI，确认插件用 Electron 对应的预编译件或头文件重建。 |
| 报 GLIBC_2.xx not found | 比对编译基线和用户系统的 glibc；考虑在受支持的最老发行版基线上重建。 |
| 报 libxxx.so 找不到 | 定位哪个 ELF 需要它；检查该库是否已声明为系统依赖，或应随包放到可被加载的位置。 |

## 5. APT 仓库的签名和验签

**哈希回答“文件内容是否匹配”，签名回答“受信发布者是否认可这份内容”。** 发布者用私钥签，用户用已核对指纹的公钥验。对标准 APT 仓库，开发团队可以用一把发布密钥覆盖两个架构。

```
客户端预先信任的仓库公钥
  └─ 验证 InRelease 的签名
       └─ 使用已签名的 SHA-256 校验所选架构的 Packages 索引
            └─ 使用包记录的 SHA-256 校验下载的 .deb
```

`Packages` 中的一条记录含包名、版本、架构、文件路径、大小和摘要。`Release` 记录各索引文件的摘要。把 Release 及签名放在一个文件里就是 `InRelease`；仓库也可提供 `Release` 加分离签名 `Release.gpg`。

### 发布方的最小练习

在已安装 GnuPG 和 reprepro 的 Linux 发布环境中，用 `gpg --full-generate-key` 创建独立练习密钥，或选用已有的练习签名密钥；使用 `gpg --list-secret-keys --fingerprint` 找到完整指纹，将其赋给 `SIGNING_FPR`。将已验收的两份 DEB 绝对路径分别赋给 `DEB_AMD64`、`DEB_ARM64`。以下命令在新的临时仓库中操作。

```
set -eu
: "${SIGNING_FPR:?需要练习密钥的完整指纹}"
: "${DEB_AMD64:?需要 amd64 安装包路径}" "${DEB_ARM64:?需要 arm64 安装包路径}"
repo=$(mktemp -d)
mkdir -p "$repo/conf"
cat > "$repo/conf/distributions" <<EOF
Origin: Desk Demo
Label: Desk Demo
Codename: stable
Architectures: amd64 arm64
Components: main
SignWith: $SIGNING_FPR
EOF

for deb in "$DEB_AMD64" "$DEB_ARM64"; do
  reprepro -b "$repo" --export=never -C main -S utils -P optional \
    includedeb stable "$deb"
done
reprepro -b "$repo" export stable
reprepro -b "$repo" list stable

gpg --export-options export-minimal --export "$SIGNING_FPR" > "$repo/desk-demo.gpg"
gpgv --keyring "$repo/desk-demo.gpg" "$repo/dists/stable/InRelease"
```

`SignWith` 令 reprepro 在导出索引时签署 Release。发布时只把 `pool/`、`dists/` 和需要分发的公钥放到下载服务。私钥保留在签名环境；在发布切换时确保新包、新索引都已经可取。正式仓库还应为公钥轮换、旧版本保留和升级安排流程。

### 用户机器的验证

从可信渠道核对公钥完整指纹，将认可的公钥安装为所有用户可读的 `/etc/apt/keyrings/desk-demo.gpg`。在测试机 `/etc/apt/sources.list.d/desk-demo.sources` 配置以下内容；域名是示例，要换成实际仓库地址。

```
Types: deb
URIs: https://packages.example.org/desk-demo/
Suites: stable
Components: main
Signed-By: /etc/apt/keyrings/desk-demo.gpg
```

执行 `sudo apt update`、`apt-cache policy desk-demo`，确认候选包来自预期仓库后执行 `sudo apt install desk-demo`。APT 会选当前系统支持的架构。直接下载一个裸 DEB 再运行 `apt install ./文件.deb`，不会为该本地文件补上这条仓库来源验证链。

[reprepro 手册](https://manpages.debian.org/stable/reprepro/reprepro.1.en.html) · [Debian 的 APT 信任机制](https://manpages.debian.org/stable/apt/apt-secure.8.en.html)

## 6. RPM 和 AppImage 的签名对象

**RPM 仓库。** 在配置好发布密钥的环境中，对两份最终 RPM 分别执行 `rpmsign --addsign 文件.rpm`。签完包再生成仓库元数据，因为签名会改变包文件的字节。用户导入经核对的公钥，用 `rpmkeys --checksig --verbose 文件.rpm` 检查有有效的签名。只看到摘要正确还不足以判断是谁发布的。若同时要求验证仓库元数据，还需签署 `repodata/repomd.xml` 并在仓库配置中启用元数据验签。

**AppImage 直接下载。** 可生成带内嵌签名的 AppImage，也可对最终文件建立哈希清单，然后签署清单。下面假设两个成品都已下载到同一目录，且 `publisher.gpg` 为用户已核对的发布公钥。

```
# 发布端
sha256sum desk-demo-x86_64.AppImage desk-demo-aarch64.AppImage > SHA256SUMS
gpg --local-user "$SIGNING_FPR" --armor --detach-sign \
    --output SHA256SUMS.asc SHA256SUMS

# 用户端，先确认是谁签的，再确认下载内容一致
gpgv --keyring ./publisher.gpg SHA256SUMS.asc SHA256SUMS &&
  sha256sum -c SHA256SUMS
```

负例可以解释故障发生在哪一层：改动测试副本中的清单，第一步验签应失败；仅改动某份 AppImage，清单验签仍可通过，第二步对该文件的哈希检查应失败。内嵌签名方案中的 `--appimage-signature` 用于显示签名；验证有效性需要独立可信的验签工具。

[RPM 包签名](https://rpm.org/docs/4.20.x/man/rpmsign.8.html) · [AppImage 签名](https://docs.appimage.org/packaging-guide/optional/signatures.html)

## 7. 真实案例与交付验收

此前对 VS Code 官方 APT 仓库做过一次只读验证。用微软公布的完整指纹核对签名者，用 `gpgv` 验证 `InRelease`，再下载 amd64 和 arm64 的 `Packages.gz`，逐一核对长度与完整 SHA-256。结果均匹配。改动本地 InRelease 副本的一个字段后，验签失败。

| 索引里的架构 | 同一次读取中观察到的文件名 |
| --- | --- |
| amd64 | code_1.117.0-1776814346_amd64.deb |
| arm64 | code_1.117.0-1776814346_arm64.deb |

这项观察验证到包索引层。两份 DEB 的记录确实来自被该密钥签署的索引；该次检查未下载、安装或启动这两份 DEB。前文的 desk-demo 构建和仓库发布命令是供复现的示例。

[VS Code 官方 Linux 安装说明](https://code.visualstudio.com/docs/setup/linux) · [微软仓库的公钥及指纹](https://learn.microsoft.com/en-us/linux/packages#how-to-use-the-gpg-repository-signing-key)

一次完整的项目验收应能回答下面四个问题。

1. 从同一提交生成的是哪两份安装包？给出版本、架构、构建记录和最终文件的 SHA-256。
2. 程序实际加载了哪些原生件？列出实际使用的插件或 helper 的 ELF 架构、运行库与来源。没有自定义原生件时，检查 Electron 主程序及随附共享库。
3. 两个架构的用户分别做了什么？从干净系统安装，启动应用，运行一次缩略图或本机后端，用实际输出验收。
4. 用户如何确认下载来源？保存一次正常验签及一次改动副本后的失败结果，指出失败发生在签名层还是哈希层。

## 8. 让双架构构建可以复查

把构建分成两个原生 Linux 作业和一个汇总作业。两个构建作业检出同一提交，使用同一锁文件，各自安装依赖。汇总作业只收集已验收的包。这样，当 arm64 缺少预编译插件时，可以单独追到对应的构建日志。

### 在每个构建作业记录三个身份

```
git rev-parse HEAD
node -p "process.platform + '/' + process.arch"
dpkg --print-architecture
sha256sum package-lock.json
```

第一行定位源码，第二行确认这次运行 npm 所用的 Node，第三行确认包管理器的架构。原生 arm64 作业通常会显示 linux/arm64 和 arm64。只修改产物文件名或包头，无法改变里面的 Electron 可执行文件。

### 从候选包到同一批发行物

每个作业从自己的 dist 目录取一个 DEB，读取 Package、Version、Architecture 后计算 SHA-256。汇总时要求同名同版本，两个架构各出现一次。最后把两个包一起导入同一个暂存仓库，再切换对外提供的索引。任一架构没通过时，保留正在提供的上一批完整索引。

```
# deb 指向这一作业刚生成的 DEB
dpkg-deb -f "$deb" Package Version Architecture
sha256sum "$deb"
```

构建记录保留源码提交、锁文件摘要、Node/Electron 版本、目标架构、包摘要和安装测试结果。构建缓存可以按锁文件、操作系统和 CPU 分组；不要在不同架构间复制已经安装好的 node_modules。

[electron-builder 命令行](https://www.electron.build/v26/docs/cli/) · [npm ci](https://docs.npmjs.com/cli/v11/commands/npm-ci/)

## 9. 从一个启动错误找到缺失的原生依赖

假设 ARM 电脑可以打开窗口，第一次生成缩略图却失败。先从安装包取出实际被加载的插件或 helper，记下精确路径。如果目标文件只出现在开发机的 node_modules，先查打包清单；如果已随包安装，再查架构、动态库和 ABI。远程控制端没有自定义插件时，把同样的检查用在 Electron 主程序及其随附的共享库上。

```
# elf 指向从成品提取的插件、共享库或可执行文件
file "$elf"
readelf -hW "$elf"
readelf -dW "$elf"
readelf -VW "$elf"
```

举例说，包标记为 arm64，插件的 Machine 却是 Advanced Micro Devices X86-64，根因在依赖安装或打包输入。若 Machine 是 AArch64，但报 libfoo.so 找不到，顺着 NEEDED 找到缺库的消费者，再决定由 DEB 的 Depends 提供，还是随应用打包并设置正确的查找位置。

如果报 GLIBC_2.xx not found，在 Version needs 节内查这份 ELF 需要的符号版本，在最低支持的发行版上用 getconf GNU_LIBC_VERSION 查询系统版本。也要检查随包的依赖库。报 NODE_MODULE_VERSION 不同时，在安装后的 Electron 主进程内记录 process.versions.modules，并对照插件预编译目标或重建目标。

### 怎样证明修复有效

同一台目标机器先重现失败，记录包哈希、准确错误和触发动作；从新构建装包后重复同一动作。缩略图示例应产出可解码的图片。当前远程控制台则应完成一次真实的任务提交、进度读取和结果读取。打开主窗口只能证明界面启动。

[GNU readelf](https://sourceware.org/binutils/docs/binutils/readelf.html) · [Electron 原生模块](https://www.electronjs.org/docs/latest/tutorial/using-native-node-modules) · [ASAR 中的文件访问](https://www.electronjs.org/docs/latest/tutorial/asar-archives)

## 10. 从已安装的旧版验证签名升级

使用可还原的测试机和独立练习软件源。先发布版本 A，按第 5 章核对签名公钥并通过 APT 安装。记录已装版本并完成一份任务，然后发布同包名、相同架构的更高版本 B。下列示例沿用教学包名 desk-demo；测试项目成品时换成其实际 Package 字段。

```
pkg=desk-demo
dpkg-query -W -f='${Status} ${Version}\n' "$pkg"
sudo apt-get --error-on=any update
apt-cache policy "$pkg"
sudo apt-get install --only-upgrade "$pkg"
dpkg-query -W -f='${Status} ${Version}\n' "$pkg"
```

升级前检查 Installed 为 A、Candidate 为 B，并核对候选来自练习源；升级后确认 Installed 为 B。用普通用户打开桌面，检查已有设置，再完成同样的一份任务。分别在 amd64 和 arm64 上保存结果，记录安装前后版本和包哈希。

### 故意破坏一个环节

在练习仓库副本上分别做两次负例。第一次只改 InRelease 的已签正文，用正确公钥执行 gpgv，预期签名失败。第二次保持 InRelease 和索引原样，只改对应 DEB 的一个字节并保持文件长度；用缓存为空的新客户端从该源下载，预期 SHA-256 不匹配。保留准确错误、退出码与被改动的对象，每个负例从干净副本开始。

### 计划换钥与故障恢复

计划换钥时，先用当前仍受信的渠道分发同时包含新旧公钥的仓库专用 keyring，确认一台旧客户端已装上，再切换仓库签名并用新客户端及升级客户端各验一次。保留一份上一版已验证的软件包和索引。若 B 出现功能回归，恢复索引只能阻止后续用户取得 B；已装 B 的机器需要可验证的修复版本，或单独验证的降级与数据兼容步骤。

### 本机 APT 演练结果

在 WSL2 的 Ubuntu 24.04.3、x86_64、APT 2.8.4 上，使用隔离的 APT 状态和一次性签名密钥，四份纯文本 DEB（1.0.0、1.1.0，各含 amd64 和 arm64 标签）均从签名源下载成功。两个架构各自的 apt-get -s 都规划了从 1.0.0 到 1.1.0 的升级。改动 InRelease 得到 BADSIG，等长更改 DEB 得到 Hash Sum mismatch，两个负例的退出码都是 100。实验验证的是索引、下载与升级选择，未在该实验中安装桌面程序。

[Debian APT 信任机制](https://manpages.debian.org/stable/apt/apt-secure.8.en.html) · [APT 软件源选项](https://manpages.debian.org/stable/apt/sources.list.5.en.html) · [apt-get 命令](https://manpages.debian.org/stable/apt/apt-get.8.en.html)

## 11. 一个真实的双架构升级实验

假设 A 在旧版桌面刚看到第一段回复就要升级，B 同时在另一账号下工作。一次成功的升级要能回答三个问题：磁盘上换成了哪个版本、新窗口找回了哪份任务、B 的任务是否受影响。下面是 Pipe RPC Desktop 从 0.1.0 到 0.1.1 的实际验收。

| 时刻 | 系统发生什么 | 用户看到什么 |
| --- | --- | --- |
| 下载候选包 | APT 用私有 HTTPS 连接和仓库签名验证 0.1.1 并预取 DEB，系统里仍安装着 0.1.0。 | A、B 均使用旧版，各自发出一份有独立标记的任务，并看到第一段进度。 |
| 替换已安装的包 | A 退出后才执行 apt-get --only-upgrade，dpkg 报告已安装版本变为 0.1.1。 | B 保留原进程、原窗口，继续观察并拿到 274。 |
| 重新连接原任务 | A 以原用户目录启动，新进程报告 0.1.1。重新输入同一账号凭据，应用按本地保存的任务标识和游标读后续事件。 | 升级前的前缀与升级后收到的文本拼接，和答案 42 完全相符。模型调用日志中每个账号各只有一次输入。 |

### 软件源出了问题，看哪一层

两种架构的新版包都能从测试 HTTPS 源取得。换错 TLS CA 时，APT 无法信任服务器证书；使用证书未覆盖的主机名时，主机名校验失败；TLS 正常但 Signed-By 指向无关公钥时，APT 无法验证仓库签名。这三个失败各自独立，APT 的退出码均为 100。排查时先看具体错误，再查对应密钥或证书。

### 为什么签名正确，APT 仍然只给旧版

首次验收时，APT 成功下载新版 InRelease，更新命令退出码为 0，但 Candidate 仍是 0.1.0。构建记录显示先生成了新版索引，再生成旧版。保持 URL、发布公钥和包内容不变，用 APT 2.8.4 重测：新版签名索引的 Date 比旧版早 3 秒，客户端保留旧候选；晚 3 秒，两个架构的 Packages 都会重新获取。修复后按发行顺序生成索引，并核对签名日期严格递增。

本轮在原生 Ubuntu 24.04 x64 和 arm64 的临时测试机上分别执行，同一架构使用两个真实 Electron 窗口、Java 账号中继和两个 Pi 1.6.1 进程，模型是可重复的本地算术夹具。私有测试源监听运行器回环地址。不同物理网络和正式发行密钥留给实际部署验收。

[查看本轮原生 CI 记录](https://github.com/cloudwallker/pipe-rpc-bridge/actions/runs/46230816246) · [复跑方法与范围](https://github.com/cloudwallker/pipe-rpc-bridge/blob/main/docs/desktop-upgrade.zh-CN.md)
