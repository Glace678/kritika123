# 16 档运行预算：选择结果、真实消费边界与仍缺的实机证据

**T01–T16 全部是工程目标，不是测量结果。** 新表放在 `kritika_test/profiles/p18/T01.xml` 至 `T16.xml`。旧硬件 CLI 的参数、旧字段和 P9 推荐保留，新增输出 `phase18`。系统探测没有提供的渲染 API 保持未知，不能凭 SoC 型号宣称驱动支持、热控不降亮度或游戏帧率。

| ID | 目标，非实测 | 有能力证据才可选择的 API（依次） | 候选帧帽（Hz） | 工作集目标上界（不是 RSS 限流） | 本机工坊缓存基准 |
| --- | --- | --- | ---: | ---: | ---: |
| T01 | 2012 年级别低内存旧本 | d3d9 | 30 | 900,000,000 B | 1024 KiB |
| T02 | 8 GB Intel UHD 轻薄本 | d3d9 | 30/58 | 1,400,000,000 B | 2048 KiB |
| T03 | Iris Xe 电池静音 | d3d9 | 30/45 | 1,600,000,000 B | 2048 KiB |
| T04 | 插电 Iris Xe / Arc 核显 | vulkan1.2 → d3d9 | 45/58/88 | 2,200,000,000 B | 4096 KiB |
| T05 | AMD 680M / 780M / 890M 核显 | vulkan1.2 → d3d9 | 45/58/117 | 3,000,000,000 B | 8192 KiB |
| T06 | Steam Deck / ROG Ally / Legion Go | vulkan1.2 | 45/60/90 | 2,600,000,000 B | 4096 KiB |
| T07 | Kirin 970 / 980 / 990 旧移动设备 | gles3.2 → gles3.0 | 30/45/60 | 1,100,000,000 B | 1024 KiB |
| T08 | 较新 Kirin 或报告 Maleoon 的移动设备 | vulkan1.3 → vulkan1.2 → gles3.2 → gles3.0 | 45/60/90 | 1,800,000,000 B | 2048 KiB |
| T09 | Tensor G1–G4 | vulkan1.2 → gles3.2 → gles3.0 | 45/60 | 1,600,000,000 B | 2048 KiB |
| T10 | Tensor G5（HSR 只参考实际 GPU） | vulkan1.3 → vulkan1.2 → gles3.2 → gles3.0 | 45/60/90 | 1,800,000,000 B | 3072 KiB |
| T11 | Snapdragon 660 / 730G / 765G / 778G | vulkan1.2 → gles3.2 → gles3.0 | 30/45/60 | 1,200,000,000 B | 1024 KiB |
| T12 | Apple A11、A12、A13 | metal | 30/60 | 1,050,000,000 B | 1024 KiB |
| T13 | Apple A14–A19 / M 系 iPad | metal3 → metal | 60/120 | 2,000,000,000 B | 4096 KiB |
| T14 | 旗舰移动 Snapdragon 8 / Dimensity 9000 系 | vulkan1.3 → vulkan1.2 → gles3.2 | 60/90/120 | 2,200,000,000 B | 4096 KiB |
| T15 | Intel 或 Apple Silicon Mac | metal3 → metal → vulkan1.2 | 60/120 | 25% 主机 RAM | 8192 KiB |
| T16 | 桌面独显，从 GTX 1060 到 RTX 5060 Ti / 5090 | vulkan1.3 → vulkan1.2 → d3d9 | 58/118/142/238 | 25% 主机 RAM | 16384 KiB |

工作集目标为固定十进制字节上限（若存在）、可用主存比例以及已报告空闲内存的一半中的较小值。A11–13 目标 **1,050,000,000 字节**，这与实测 Jetsam 上限不是同一件事。T15 按主存 25% 给目标；未知内存不伪造固定上限。实际可强制的只有本项目显式接管的工坊数组缓存。XML 中的温度、功耗、GI、PhysX Hz 和粒子数是目标或提示，未接入硬件控制或原版游戏，不是假装实现的效果。

## 使用和实际执行位置

1. 任一仓库运行 `python3 tools/kritika_ctl.py tune-hardware`。这台实际 Linux 云机返回 9 CPU、9967 MiB RAM、GPU 未取得、VRAM 未测，`phase18.id/backend/render_cap_hz` 都是空；没有将“0”当作一颗 512 MB 显卡。
2. 有真实设备能力记录时可传 `--phase18-facts facts.json`。字段可包括 `os/gpu/soc/device/form/power/thermal`、`ram_mib/free_mib/vram_mib/refresh_hz/apple_family` 与真实报告的 `apis` 数组。普通文本结果明确标注用户提供，不会伪装成本机探测。单纯制作计划可手选 `--phase18-tier T12`，结果保留 `manual_override: true`。
3. 加 `--emit-phase18-plan 新预算.json` 输出独立 SHA。工坊 `python3 model_viewer_upgrade/p9_workshop.py --p18-plan 新预算.json --p18-plan-sha256 独立摘要` 校验计划及原始档位 XML 的 SHA 后，**真正设置** `MotionCache.limit`。旧 `--motion-cache-kib` 只能再收紧；无 Phase 18 参数时保留旧行为。
4. 打开工坊打印的回环地址，在同源 `/zenith/runtime-budget` 能读到已实际设置的最大字节数、当前保留的数组字节数与档位。它不测硬件功耗、GPU 温度或进程总内存。API/帧帽只作提示，不在此设置系统电源、原版启动器或游戏战斗频率。

## 实际跑过什么

一次 **1.17 秒** 冒烟：16 份合成能力描述各命中预设 T01–T16；T16 的 240 Hz 输入给 238 Hz 建议；只报告 `metal3` 的 A11 输入不选用该接口；“Snapdragon 788”不被偷偷改写成 778G。另在真实 Linux 工坊里输入合成 T12 严重热压，启用 256 KiB 数组上限；先后保留两块不同的 180,000 字节数组，前一块被淘汰，实际 HTTP 返回 `cache_limit_bytes=262144`、`cache_retained_bytes=180000`。这是**实际的本地缓存执行 + 合成的热信号**，绝非实际 iPhone 温度测量。

**实体设备测量：0/16。** Windows/GPU 与 Android、iPhone、iPad、Mac 的画面、真实帧时间、温度、功耗、续航、触觉、Jetsam、屏幕亮度均未由本轮证明。既没有改配置绕开客户端保护，也没有运行旧安装器。

## 已查证或特意保留未知的设备事实

- [Apple 官方 Metal GPU 能力表](https://developer.apple.com/metal/Metal-Feature-Set-Tables.pdf)将 A11、A12、A13 分属 Apple4、5、6，以 A14 开始的系列支持更新的 Metal 软件族；实际选择仍应查 [MTLDevice 能力](https://developer.apple.com/documentation/metal/detecting-gpu-features-and-metal-software-versions)，而不是用营销型号硬开 Metal 3。
- [Qualcomm 778G 产品页](https://www.qualcomm.com/smartphones/products/7-series/snapdragon-778g-5g-mobile-platform)明确列出 778G。附件中的“788”没有核到同名官方条目，留作未验证标签，**不是**断言该芯片不存在。手选 T11 只能测试策略。
- [Google 的 Tensor G5 介绍](https://blog.google/products-and-platforms/devices/pixel/tensor-g5-pixel-10/)确认处理器所属系列，本工具不据此臆测 GPU。前到后排序提示要求同时提供 PowerVR 渲染器标签，不承诺“零着色开销”。
- [Android PowerManager](https://developer.android.com/reference/android/os/PowerManager#getThermalHeadroom(int)) 的 thermal headroom 是热包络估计，并不是摄氏度。当前仅消费明确给出的状态，不把预测换算成壳温；未知传感器保持未知。


### 移动练习面板 v0.2 的实际消费边界

安卓和 iOS 的自有离线面板现提供能力桥与手选档；前者在 API 34 真实编译，后者只有工程和语法检查。Linux Chromium 用 8 组**合成**原生事件命中 T07–T14，对应上限为 60/90/60/90/60/60/120/120 Hz；真正限制的是练习面板的 SVG 绘制，不是游戏帧率。细节和包散列见 [触控练习证据](PHASE18_TOUCH_PRACTICE.md)。[Qualcomm 778G 平台简报的料号](https://www.qualcomm.com/content/dam/qcomm-martech/dm-assets/documents/Snapdragon-778G-5G-Product-Brief.pdf)与 [AOSP gs101 的系统型号](https://android.googlesource.com/device/google/gs101/+/refs/tags/android-14.0.0_r64/device-common.mk)可帮助理解真实系统标签为什么不总是营销名。未知标签继续允许用户手选但不自动确认为某型号。
