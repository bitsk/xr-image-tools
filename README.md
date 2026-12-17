# openKylin XR 空间智能版本 · 系统组装

多系统 rootfs 的准备和组件组装。系统、型号与使用场景分别扩展，首批为 Debian / SteamOS 和 MIX A081。

构建余量、数据盘配置和中间产物回收见 [构建空间规则](docs/storage.md)。

```sh
python3 tools/rootfs.py plan --system debian --device a081 --profile debug
python3 tools/rootfs.py plan --system steamos --device a081 --profile vr
python3 tools/rootfs.py prepare --system steamos --source /archives/official-steamos.zip --output /new/prepared
python3 tools/rootfs.py prepare --system debian --source https://deb.debian.org/debian --output /new/prepared
python3 tools/rootfs.py assemble --system steamos --base-archive /prepared/rootfs.tar.zst --artifacts /private/artifact-map.json --output /new/bundle
```

prepare 仅在主机准备新目录：SteamOS 核对官方 archive/image/partition 摘要并保留元数据；Debian 使用 debootstrap foreign-stage（需要 debootstrap 和相应主机权限），第二阶段必须在目标架构完成。SteamOS Python 依赖版本见 systems/steamos/legacy/profile.json。

assemble 生成基础归档的原样副本、设备配置 overlay.tar 和锁定提交/摘要的 manifest.json。artifact-map 是本地 JSON 数组，每项含 source、根相对 destination、sha256，用于输入各组件构建产物；不会自动启用服务、安装厂商库、封装 recovery 或刷写设备。没有 --artifacts 时只有板级配置，不构成完整 VR 运行系统。

新系统：在 systems/<name>/ 添加 adapter.json、adapter.py；prepare.program/arguments 是统一入口，输出 rootfs 归档。新型号：devices/<model>/model.json 声明兼容系统、架构与文件 overlay。新组合：profiles/<name>.json 选择组件，components.lock.json 固定 Git 提交。计划与组装自动使用新增条目，不需要创建更多 OS 仓库。

`lumen-spatial-companion` 固定 openKylin XR 1.0 的合成器、窗口管理器、协议库、伴生体、桥接、空间样式和天象资产输入。使用 `tools/components.py checkout --profile lumen-spatial-companion` 核对同批源码。整机镜像另有发行门禁。

### 主机连接光学 AR 眼镜

`lumen-ar-companion` 为 amd64 主机构建 `openkylin-xr-companion-ar`，与 MIX、VR700 共用 `components.lock.json` 中的应用、Spatial Kit、协议、HyperSpace 和 Vultra 提交。架构与设备配置只选择构建项和驱动。目前仅 `xr-monado` 的光学显示后端允许在 `profile_commits` 声明差异，须写明原因和合流条件。待两种架构同源构建、板端运行库与头文件摘要复核、板端直显和眼镜 HID 与显示租约验收通过后删除该例外。构建机需要 CMake、Ninja、Rust、glslangValidator、Vulkan、Eigen、libudev、HIDAPI/libusb、XCB RandR、Wayland 协议与 DRM 开发文件，Cargo 依赖需已离线准备。指定共享构建区、离线配置、源码缓存和输出目录后执行

```sh
export LUMEN_BUILD_ROOT XR_CARGO_CONFIG SMITHAY_CRATE
# 若 Wayland 使用单独的离线依赖索引，另设 XR_WAYLAND_CARGO_CONFIG。
python3 tools/components.py build --profile lumen-ar-companion --source-cache "$WORKSPACE" --output "$OUTPUT"
dpkg-deb -x "$OUTPUT"/packages/openkylin-xr-companion-ar_*.deb "$PREFIX"
"$PREFIX/usr/bin/xr-shell-ar"
```

在已登录的 X11 或 Xwayland 桌面一次连接一副眼镜。解包运行需要当前用户已有 USB 访问权限。安装包提供两款设备的本地活动会话访问规则。启动前在眼镜端选好同像或左右分屏，显示缩放设为 100%。启动器沿用当前模式，F12 水平回正，Esc 逐层返回，F10 退出。窗口服务和设置代理使用会话私有套接字。若眼镜切回同像后仍显示分屏，可重新插拔 USB-C 恢复。独占模式使用 `--lease CONNECTOR`，需要桌面明确授予非桌面接口和双目时序。

systems/*/legacy/ 保留原有设备侧初始化/配置和镜像配方；其中 /mnt/osstore 等路径属于既有 A081 安装流程，不能当作通用主机命令直接运行。相邻 openkylin-xr-integration 的 devices/a081/ 保存已用的音频、传感器、热控来源；网络凭据、厂商固件和库不进入 Git。

这次是源码拆分和离线构建迁移，未重新验收硬件；已验证系统与 recovery 回退保持原状。工程架构、迁移状态、Wiki 与 Blog 见 [openkylin-xr-docs](https://github.com/bitsk/openkylin-xr-docs)。

## Lumen 开发包升版

更新组件锁时，先在所属仓库递增 `debian/changelog` 的版本。文件管理和影院从 `Cargo.toml` 取版本，需同步 `Cargo.lock`。在 `build-recipes.json` 的 `version_inputs` 中登记参与编译的组件依赖。公共 SDK 变化时，静态链接它的应用也需要升版。只在运行时调用的服务无需跟随升版。

先提交各组件并更新 `components.lock.json` 中的提交号。在本仓库运行下列命令，以相邻的组件 Git 仓库读取锁定提交。

```sh
python3 tools/components.py versions --source-cache .. --update
python3 tools/components.py versions --source-cache ..
python3 -m unittest discover -s tests -p test_release_inputs.py
```

更新命令按 Debian 版本规则列出漏升版的组件。全部通过后才写入同一份组件锁。计划和构建检查源码、配方与依赖摘要，建索引时核对实际 deb 版本。相同输入可重复构建。提交组件锁时一并提交更新后的版本记录。

## 固定版本原厂二进制

原厂依赖改由独立公开 [xr-vendor-assets](https://github.com/bitsk/xr-vendor-assets) 的 Release 提供；本仓库只保存 devices/a081/vendor.lock.json 中的资产 ID、归档与逐文件 SHA-256。无需反复提取原厂镜像：

```sh
python3 tools/vendor.py fetch --output /new/vendor-cache
python3 tools/vendor.py verify --cache /new/vendor-cache
python3 tools/rootfs.py assemble --system steamos --base-archive /prepared/rootfs.tar.zst --vendor-cache /new/vendor-cache --artifacts /private/native-artifacts.json --output /new/bundle
```

下载使用现有 gh 登录；之后 verify/assemble 只读取本地缓存。`--bundle firmware` 可只下载板级固件，供 maintenance profile 使用。所有 native artifacts 仍由对应源码构建，厂商包不包含它们；per-device persist 校准单独本机备份并注入。型号包缺少校准时不代表可完成跟踪验收。未提供 --vendor-cache 的组装仍允许生成配置包，manifest 会明确 vendor_included=false。

通用启动环境不包含安装分区 UUID。启动时通过 `xr.osstore_uuid=<UUID>`，或私有 initramfs 的 `/etc/xr-device.conf` 中的 `osstore_uuid` 提供本机身份；缺少身份时停止启动，不跳过分区检查。包含私人身份或校准的镜像只在本地保管。

## openKylin 打包

本仓库包含独立的 `debian/` 配方。使用目标发行线的干净构建环境运行 `dpkg-buildpackage -us -uc -b`，预先准备 Build-Depends 和离线构建输入。包构建、目标系统安装和设备验收分别记录。

当前迁移不自动启用竞争采集、切换活动运行时或写设备启动分区；已有验证基线继续保留。

## 原生 XR 场景会话

`xr-shell-session` 是已经运行的真实 OpenXR 会话中的前台场景应用入口，消费父会话提供的 `XR_RUNTIME_JSON`、Vulkan ICD 和兼容层环境。它不启动模拟器、硬件采集、跟踪生产者或音频服务，也不修改全局运行时选择。以已登录的普通用户运行：

该入口由独立的 `xr-shell-session` 包提供，目标设备不需要安装带镜像制作依赖的 `xr-image-builder`。原生 loader 必须以 `libopenxr_loader.so.1` 可被动态链接器查找到；入口会检查并记录实际映射。可用目标发行版的系统包，或由父会话通过私有 `LD_LIBRARY_PATH` 提供经过核验的本机运行时 loader；本包不会下载、替换或重新选择运行时。

```sh
xr-shell-session --debug-input
xr-shell-session --prefix /opt/xr-development --seconds 30
```

所选 prefix 必须提供 `xr-shell`、`xr-shellctl`、`xr-window-server`、`xr-dock`、`xr-system-ui`，以及 `share/xr/environments/qingkong/environment.json`；可用 `--environment` 指定其他环境描述。Shell 保持真实登录用户的 `XDG_RUNTIME_DIR`，组件单独使用私有 Wayland socket、运行与配置目录及 D-Bus。默认带 Xwayland 和 Fcitx 的 `keyboard-us`/`pinyin` 组；缺少依赖会明确失败，可显式用 `--no-xwayland` 或 `--no-ime` 关闭对应功能。Pulse 客户端指向原登录用户的服务，禁止自动派生新音频服务。

外层收到 SIGTERM 后只通知其拥有的内部 helper。helper 先请求 Shell 正常退出并等待 OpenXR/GPU 清理，再回收组件；最后私有 D-Bus 退出并清理身份匹配的激活进程与挂载。正常退出码为零，超时或异常退出会保留失败状态，不将强制终止标为正常。状态默认写入 `~/.local/state/xr-shell-session/run-*`，`latest` 记录最近目录：`ready.json` 和 `startup-snapshot.json` 记录真实组件场景发布，`captures/` 保存 Shell 产物，`summary.json`、`children.json`、`lifecycle.jsonl` 与 `session-result.json` 记录进程、退出顺序和清理结果。运行时本体与跟踪服务不由此入口停止。Fcitx 组配置检查不代表中文预编辑已验收。

沉浸式应用的安装描述位于 `/usr/share/xr/applications/<id>.json`，包含
`schema: 1` 和绝对路径的 `argv`。在应用库使用 `X-XR-Immersive=true`，
入口执行 `xr-shell-session --launch-application <id>`。场景管理进程等
Shell 释放自己的 OpenXR 会话后，以当前用户启动游戏。退出后 Shell
在同一个运行时恢复显示，桌面连接、窗口与布局保留。


## HyperSpace 通用 WiVRn 桌面

通用主机的 WiVRn 桌面可用 `xr-build-components build --series lumen --profile streaming-desktop
--output NEW_DIRECTORY` 构建。按目标架构提供工具链，安装该 profile 的 `packages`
清单，不安装生成目录中的 A081 会话管理包或镜像制作工具。主机另需 Vulkan 驱动、
OpenXR loader、WiVRn 和 xr-dsh-runtime。头显提供跟踪和输入。

XR SIG WiVRn 控制台的“连接后启动应用”可设为
`/usr/bin/xr-shell-wivrn --wait-for-headset`，允许服务发布头显状态前的短暂初始化。
该入口解析当前 WiVRn manifest 后调用 `xr-shell-session`，保留主机图形环境，
不启动设备采集、不修改全局 runtime。无线会话的空间设置通过登录总线管理 WiVRn 配对与编码，码率由头显调节。
断开后的退出由原有 OpenXR 会话生命周期处理；安装与等待连接不表示串流验收通过。

## openKylin 3.0 ARM64 基础系统

`systems/openkylin/source.lock.json` 固定官方桌面 ISO、长度和摘要。下载后核对官方 MD5 及锁定的 SHA-256，并把 SHA-256 写入 ISO 同名的 `.sha256` 文件：

```sh
python3 tools/rootfs.py prepare --system openkylin --profile a081-kernel --source /archives/openkylin-arm64.iso --output /new/prepared
python3 tools/rootfs.py assemble --system openkylin --profile a081-kernel --base-archive /new/prepared/rootfs.tar --package-manifest /new/mix-build/build-manifest.json --vendor-cache /new/mix-vendor-cache --output /new/bundle
```

VR700 组装使用 `--device vr700`，默认选择 `vr700-kernel`。先用相应 profile 构建组件，再用所选型号的 `vendor.lock.json` 准备缓存。组装会检查内核包型号，并校验、装入该型号的功放和 ADSP 固件。

主机需要 `xorriso` 与 `squashfs-tools-ng` 的 `sqfs2tar`。直接转换保留数值所有权、硬链接、权限和扩展属性，无需 root 或 fakeroot，也不会漏掉普通用户不可读取的源文件。官方 ARM64 ISO 的 ISO9660 大文件长度有 4 GiB 截断；适配器检查 squashfs 头和边界，恢复连续数据区后强制校验 ISO 内 SHA-256，任何不一致均停止。

产物是官方 live 文件系统。设备安装另需板级固件、与启动内核一致的模块、公开 `huanghe` 软件源及原生系统配置；镜像中的工厂构建代理源不能当作公开更新源。A081 原生配置入口属于相邻 `openkylin-xr-integration/devices/a081/openkylin/`。共用 `systems/steamos/legacy/init` 支持一次性 `next-system=openkylin`，消费选择器后回退默认 Debian。私有 osstore UUID 从 `xr-device.conf` 或启动参数注入。包构建、原生安装、系统启动、桌面输出与佩戴验收分别记录。

原生与通用桌面启动器在隔离 XDG 配置前保留用户配置根，并向 System UI
传入 `XR_SYSTEM_UI_PREFERENCES_FILE`；仅自身 taskbar 偏好跨会话保留。
Wayland、D-Bus、输入法及其余组件配置仍使用原有私有目录和清理生命周期。

## 可选手输入组合

`--system openkylin --profile vr-hands` 选择独立手追踪、会话与运行时组件。
`openkylin-xr-hands` 安装通用接入，`xr-hand-backend-quest-dsp` 为单独的可选非自由后端源码包；
模型权重、原厂 DSP 库及私有标定仍通过本地摘要锁导入。安装与组装不自动切换输入或启动相机。

组件锁固定 bitsk GitHub 上的准确提交；公开头文件摘要随对应提交固定。
`xr-build-components` 从这些 Git 快照构建，工作树中的未提交候选改动不会进入产物。

HyperSpace 是 XR 空间桌面，Vultra 是其空间合成器，晴空是可选空间主题。系统正式名称为 **openKylin XR 空间智能版本**。WiVRn 入口清除本机设备控制提供者与设备资源选择，使用远端 OpenXR 能力；不会把 MIX 的相机或跟踪路径带入串流会话。

离线缓存可用 `xr-vendor-cache fetch --lock MODEL_LOCK --archives ARCHIVES --output CACHE` 从本地发行归档导入，校验规则与在线下载一致。

## 上层桌面协作开发

从新电脑获取固定提交、开发依赖、按组件构建和选择运行时，见
[桌面协作开发入口](https://github.com/bitsk/openkylin-xr-docs/blob/main/wiki/desktop-development.md)。
`streaming-desktop` 只选择上层桌面和通用会话辅助包，不需要 OEM 固件或设备校准。
`environments/desktop-native.json` 允许按 Cargo.lock 从公开 registry 获取构建依赖；
首次填充后可以离线复用缓存。源码仍只从组件锁指定的 Git 提交获取。

## 选择发行版配方

`xr-build-components` 和 `xr-image-builder` 使用相同的发行版选择规则。`lumen-board-vr700`、`lumen-board-mix` 等 Lumen 专属 profile 直接使用根目录的 1.0 组件锁、构建配方和仓库清单。原有 Alpha profile 名默认使用 `series/alpha/` 内对应的完整输入集。

同名 profile 可以显式选择发行版，例如 `xr-build-components plan --series lumen --profile vr700-kernel --architecture arm64 --output PLAN` 或 `--series alpha --profile vr700-kernel`。生成的构建记录包含所选组件锁、配方及 profile 的摘要。

The Lumen VR700 board recipe verifies the Direct and native OpenXR package
members against the locked build digests. The xr36 Direct library and header
are optical input candidates pending headset acceptance. The three native
OpenXR files retain their scanout digests. The xr34 scanout record remains
in the 1.0 roadmap. A matching build does not promote a device baseline.
Supply the ARM64 SDK CMake
toolchain through `XR_MONADO_RUNTIME_TOOLCHAIN` in the component build
environment and include its SHA-256 in `inputs`. A digest-locked
`CMAKE_TOOLCHAIN_FILE` also serves as the runtime toolchain when both builds
use the same SDK. The Debian build stages all native packages, then reuses the
CMake directory for the scanout configuration. Package dependency generation
runs on the final ELF files. The OpenXR binding generator traverses inherited
profiles by name. The build manifest records its source and derived hashes,
Python version, and the verified package members.

### Offline Mandarin speech for Zhiwei

`python3 tools/zhiwei_speech.py --inputs INPUTS --output OUTPUT` builds the optional ARM64
`xr-zhiwei-speech` package. Supply the artifacts named in
`systems/openkylin/zhiwei-speech.sha256`. Download the CPython 3.12 manylinux aarch64
[sherpa-onnx](https://pypi.org/project/sherpa-onnx/2.0.4/#files) and matching
[core](https://pypi.org/project/sherpa-onnx-core/2.0.4/#files) wheels as
`sherpa.whl` and `sherpa-core.whl`, and the
[Paraformer Small archive](https://github.com/k2-fsa/sherpa-onnx/releases/download/asr-models/sherpa-onnx-paraformer-zh-small-2024-03-09.tar.bz2)
as `paraformer.tar.bz2`. The builder verifies every digest before unpacking and uses no network.
The model is a separate input. Review its upstream terms before distributing images.
The capsule uses private Python modules and the system PipeWire session. Check microphone
input and recognition separately from `xr-zhiwei --status`, which only checks availability.

### On-device conversation and read-aloud

Build the optional ARM64 resource package with
`python3 tools/zhiwei_dialog.py --inputs INPUTS --output OUTPUT`. Install it
alongside the speech package and `xr-agent-dsh` with conversation support.
The four inputs are pinned in `systems/openkylin/zhiwei-dialog.sha256`.

| Local filename | Origin |
| --- | --- |
| `piper-arm64.tgz` | [Piper Linux aarch64](https://github.com/rhasspy/piper/releases/download/2023.11.14-2/piper_linux_aarch64.tar.gz) |
| `xlow.onnx` | [Mandarin Huayan x_low](https://huggingface.co/rhasspy/piper-voices/resolve/main/zh/zh_CN/huayan/x_low/zh_CN-huayan-x_low.onnx) |
| `xlow.onnx.json` | [Huayan phoneme and sample rate configuration](https://huggingface.co/rhasspy/piper-voices/resolve/main/zh/zh_CN/huayan/x_low/zh_CN-huayan-x_low.onnx.json) |
| `silero_vad.onnx` | [Silero VAD](https://github.com/k2-fsa/sherpa-onnx/releases/download/asr-models/silero_vad.onnx) |

Use the private Piper runtime only with its bundled libraries. A functioning
PipeWire session, WirePlumber and the WebRTC echo cancellation module are
required for conversation. The inputs are downloaded separately. Review the
upstream voice model and runtime terms before redistributing binaries.
