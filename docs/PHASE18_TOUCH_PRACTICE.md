# 弧庭触控练习室：能运行的范围与未验证的边界

这是独立练习应用，不是原版《疾风之刃》手机版或输入插件。它不连接游戏、不读取/修改游戏内存或协议、不生成正式战斗命中与冷却。不要把练习事件数视为实际出招数。

## 怎么打开、怎么练

- 工坊：在客户端仓库运行 `python3 model_viewer_upgrade/p9_workshop.py --port 0`，打开输出的 127.0.0.1 地址，点击“弧庭触控练习室”。也可打开同源 `/zenith/touch-practice/`。无须上传素材。
- Android：提供独立包 `org.jfzr.p18.practice` 的可复核调试构建，没有网络、文件、覆盖层等权限。它不是补丁、不发布到商店，也无需打开其他客户端。这里没有手机或模拟器安装证据。
- iPhone/iPad：在有 Xcode 的 Mac 打开 `cross_platform_runtimes/ios/input/Practice/P18Practice.xcodeproj` 的 `P18Practice` scheme。默认没有团队凭据；模拟器构建与自有签名真机安装必须分别确认。不能把 Linux 语法树检查称为生成 IPA。
- 默认右手出招，左侧下半区任意落指激活浮动摇杆。半径 45 CSS 像素内把位移映射到单位向量，最内侧 12% 为死区。练习区四周保留 12 像素给系统手势；可操作区域至少 304×216，不够大时提示旋转。
- **普攻**按下发一次意图。仍持有同一指针并收到对应编号的练习回执，才允许下一次请求。300 ms 是本演示宿主的节拍，不是原版技能帧；松开、系统取消或失焦后不追补历史输入。
- **格挡**按下与松开分离，取消同样收尾；**闪避**独立按下；**锁敌**切换练习标记。空白区滑动调整视角；体感仅在手动同意、浏览器确有旋转数据时生效，否则仍可手动滑动。
- **技能**：按“技能”后向内滑，屏幕亮起五向扇区；有效方向松手才产生一个带槽位与单位瞄准向量的练习意图。移入有文字标记的取消区或留在中心就不施放。**觉醒**需要持有至少 260 ms 且向内滑过 32 像素；单点不会误触。这是触控识别设计，不是对真实战斗帧的修改。
- 双指模板的格挡和觉醒在拇指区；三指把格挡移到上排；四指再把觉醒交给另一侧食指。“左手出招”镜像所有槽位。启用“调整键位”拖放，过近或靠边的位置拒绝保存；相对位置按横竖屏、模板保存，可独立恢复默认。系统禁用储存时仅本次会话生效。
- **触觉**默认关闭。主动选择后才发送三种固定提示；Android 走定向消息端口与系统反馈，iOS 只接受来自当前自有主帧的枚举并用 UIKit 反馈。没有对任何实体马达强度或 Taptic/LRA 兼容性作测量。
- SVG 静止时无常驻动画循环。连续摇杆移动时才逐帧绘制，按需进行触觉或视角更新；这条代码级做法不等于已测温度、功耗、内存上限或延迟。

## 历史 v0.1 证据：分清网页、Android 构建与 Apple 静态检查

| 实际环境 | 结果 | 不证明什么 |
| --- | --- | --- |
| 沙箱 Chromium 156.0.8078.159，840×425、合成触摸 | 5.91 秒一次完成：双指移动与独立格挡，取消归零；单点觉醒没有触发，长按内滑才触发；左右手都选中槽 1，取消区撤回；普攻长按请求两次且松开后不续发；四指键位纵移 60 px、重新载入能恢复；滑动改变视角。真实回环路由拒绝未知文件 (404) 和跨源 Origin (403)，零页面脚本错误。 | 不是真人动作、不是真机输入延时、不是真游戏结算。 |
| Debian x86_64、OpenJDK 21、真实 Android 28 平台、D8 8.3.37 | 3 个 Java 源→4 个类、7,940 字节 DEX；6 个共享资源逐字节对照；新 APK 25,385 字节，SHA-256 `2703e1cc09e7234a6bcc3181a0c4e18b8e7821371d90e4ac0808112e3772d199`。一次性调试签名；独立验证 v2 签名、ZIP 对齐、清单包名/启动 Activity、无权限。 | 非原版 APK、非 Play 发行签名，无模拟器、设备安装、GPU、温度或触觉数据。新构建用新临时密钥，不保证相同成品散列。 |
| Linux 工程工具，不含 Apple SDK | 解析 Xcode 工程 23 个对象、1 个共享 scheme、3 份 Swift 语法树、iPhone 的 3 种及 iPad 的 4 种屏幕方向，工程解析到同一目录的 6 个网页文件；包含陀螺仪用途说明。 | 未用 xcodebuild、未编译/链接 SDK、未签名、无模拟器或设备；A11 至 A19 Pro、Jetsam、减亮和触觉全都未验。 |

## 复核与实现位置

- 共享布局、动作所有权、渲染、DOM/练习宿主：`cross_platform_runtimes/mobile/touch_practice/{layout,gestures,paint,practice}.js`。
- Android 活动与受限本地资源、触觉：`cross_platform_runtimes/android/input/practice/`。构建 `tools/p18_build_touch_practice.py --help`：显式传平台 JAR、JDK、D8、aapt、zipalign、apksigner，必须输出到新目录。Java 堆 2 GiB，DEX 不超过两线程。调试私钥仅在临时目录，永不随包、仓库或备份交付。
- iOS 工程仅使用 UIKit/WebKit 的正常接口，以 safeAreaLayoutGuide 布局并限定资源，不会拦截或处理其他应用的输入。检查器 `tools/p18_apple_project_check.py` 对应 `openstep-parser==2.0.3`、`tree-sitter-swift==0.7.4`，不代替 Apple SDK。
- 浏览器冒烟 `tools/p18_touch_practice_smoke.py --chromium /path/to/chromium --output /path/to/new.json`。需要 Playwright 及不会关闭浏览器沙箱的运行环境。
- 官方接口/工具来源：[Android WebView](https://developer.android.com/reference/android/webkit/WebView)、[Google R8/D8 8.3.37](https://r8.googlesource.com/r8/+/refs/tags/8.3.37)、[UIKit 安全区域](https://developer.apple.com/documentation/uikit/uiview/safeareainsets)、[WebKit 私有方案处理器](https://developer.apple.com/documentation/webkit/wkurlschemehandler)。


## v0.2：系统能力接入、节拍实作与第二个独立 APK

“设备／绘制”栏可以保持自动，也可显式选择移动档 T07–T14。Android 通过公开 API 获取已报告的 GLES/Vulkan 版本、当前刷新率、系统低电量与可用 RAM；API 29+ 接收热状态变化、API 31+ 读 SoC 标签。旧设备没有数据就显示未知：不读设备唯一标识、不联外、不打开游戏。iOS 源使用当前 Metal 设备与 GPU family、系统热状态、低电量通知和屏幕刷新能力；只有 Xcode 和实机能验证这些分支。两端都把自有面板允许读取的能力送往同源页面，本项目不把设备状态上传到服务端。

与只写配置文件不同，练习区的绘制循环实际消费档位的帧帽；降频只限制新的 SVG 绘制，不丢弃指针输入。共享预算 JS 由同一份 16 档 XML 生成，构建前核对文本。未向原版进程注入，没有更改战斗结算、系统亮度或系统热策略。

| v0.2 验证类别 | 证据及边界 |
| --- | --- |
| Android/Linux 交叉构建 | API 34，min 23 / target 34、JDK 21、D8 8.3.37；4 个 Java 源得到 10 个类，DEX 14,528 B，8 个网页资源逐字复核；APK **33,732 B**，SHA-256 `55d69b146c0ce2b8a89560dae0516b68c5dd2519d0aa9c4fcea86cc42e9f3867`。无权限、真实临时调试 v2 签名和 ZIP 对齐均独立验证。此包使用新的临时密钥，不承诺覆盖安装 v0.1；没有在 Android 模拟器或设备上安装。 |
| Chromium 156.0.8078.159 / Linux 软件绘制 | 一次 6.53 秒、840×425 合成触控。T07–T14 的 8 组合成公开能力，浏览器与 XML/Python 策略四个可观察字段一致；未知“788”未乱选。合成 Apple4 严重热压将面板设成 30 Hz 上限；实测 800.9 ms 内发生 11 次 SVG 更新，同时摇杆仍读到 `0.87,0.00`。另验旧八类手势、7 个子资源 HTTP 200、未知请求 404、跨源 403、无脚本错误。该次更新数不是实机 FPS 或热数据。 |
| Apple/Linux 静态 | 23 个工程对象、同一 scheme、3 个 Swift 语法树、8 个共享文件。未用 Apple SDK 类型检查、未生成 IPA、未签名，无实体/模拟器。 |
| 设备、温度与功耗 | 0 台设备；无屏幕亮度、持稳 FPS、能耗、延迟、真机触觉或 Jetsam 结论。 |

参考：[AOSP API 34 公开平台 JAR](https://android.googlesource.com/platform/prebuilts/sdk/+/refs/heads/main/34/public/android.jar)、[Android Build.SOC_MODEL](https://developer.android.com/reference/android/os/Build#SOC_MODEL)、[系统热状态](https://developer.android.com/reference/android/os/PowerManager)、[Apple ProcessInfo](https://developer.apple.com/documentation/foundation/processinfo)。
