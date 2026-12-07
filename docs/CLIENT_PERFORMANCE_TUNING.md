# 客户端性能配置：先确认读取，再谈帧率

本次**没有**在 Windows D3D9 下测得帧率提升。正式模板只把两个已注册的调试写盘开关显式设为 false；不改画质、纹理池、背景加载、帧率上限、声音或视野。保留独立诊断模板，出现异常再短时打开。不要拿日志文件大小、静态字符串或 Linux PowerShell 测试代替 FPS 实测。

## 方法和范围
参考可执行文件的指纹、地址坐标和 UI 根因见 [UI 证据](UI_ROOT_CAUSE_ANALYSIS.md)。可选扫描器用 pefile、Capstone 对**该精确版本**的本地 PE32 做静态检查。不同版本不复用地址。主注册块内有 496 处调用同一注册器 `0x004495D0`；490 处能恢复直接构造的节、键、默认值，涉及 71 个节。其余 6 处包含动态构造或未被匹配的参数，工具以地址报告，不擅自填值。共享程序含不止一类模块，注册不等于当前客户端运行路径必然读取。仅输出调优相关节，非调优默认值、非必要路径和地址字符串不发布。另在独立的 Option 读写过程中提取 28 个节点或容器名，并与所给质量预设交叉比对。此清点不是“整个可执行文件所有 XML 用途已经证明”。

### 可确认的常用设置
| 原生位置 | 参考构建注册默认值 | 解释 |
|---|---|---|
| logging.enable @ `0x0044AFC9` | true | 正式模板原已关闭，不据此推断所有独立的 debug sink 都停写。 |
| logging.debuglogenable @ `0x0044E185` | true | **本次显式关闭**。避免正式模板意外打开通用调试日志，不更改原生加载器。 |
| logging.uilogenable @ `0x0044E52F`；logging.uidebuglogenable @ `0x0044E5B5` | false；false | 前者原已关闭，后者**本次显式关闭**。UI 日志独立消费者见根因报告。 |
| logging.uilogfilebasename @ `0x0044E63B` | uilog.apl | 它是命名项，不是启用开关。不要据文件名估计吞吐或硬盘收益。 |
| sdb.preloading @ `0x0044B2ED`；sdb.isxml @ `0x0044B267` | true；false | 前者保留原模板 true；后者维持本地 XML 配置原选项。不用改变加载顺序换取未经测量的收益。 |
| audio.enable @ `0x0044E7CD`；camera.fov @ `0x0044E8D9` | true；45.0 | 保留。没有关闭声音或缩小视野来“提高 FPS”。 |
| graphics.backgroundloadmipmap @ `0x0044F999` | false | 有注册证据，但没有显存和画面测试，不新增到安装模板。 |
| ui.entry / floatingheader / headstamp / uifont | main.swf / FloatingHeader.swf / HeadStamp.swf / fontconfig.xml | 注册调用依次为 `0x0044FC3A`、`0x0044FCC0`、`0x0044FD46`、`0x0044FDCC`。保留原装文件。 |

**边界**：有些一期模板字段不能由直接字面量注册确认（例如 FMOD 附加文件和附加镜头高度），本次原样保留，不能当作本次已验证的调优旋钮。有些键是动态拼接，搜不到单个字面量不能证明无效。不新增“失焦挂起”、万能贴图池或类似猜测标签。焦点不在游戏时的帧率和挂起进程并非同一件事。

### 画质预设不是引擎全局默认值
下表的值来自本次提供的单份高画质配置，**不是**全部用户的默认或推荐值。代码位置是处理相应键的精确读/写点（不是资源文件地址）。硬件映射参考表有 Nvidia、AMD、Etc 三分支；纹理配置另分动态、静态、软件、RenderTarget 等类型。它们属于质量资源，而不是任意可放入 systemconfig.xml 的键。没有把这些资源复制进公开仓。

| 节点 | 预设值 | 写位置（VA） | 读位置（VA） |
|---|---|---|---|
| Resolution | `(0, 0 )` | `0xD837E0` | `0xD85854` |
| FXAAEnable | `1` | `0xD837FE` | `0xD859F4` |
| TextureSize | `0` | `0xD8381C` | `0xD85B26` |
| BackGlowEffect | `1` | `0xD8383A` | `0xD85EB5` |
| BlurEffect | `1` | `0xD83858` | `0xD867B3` |
| ClimateEffect | `1` | `0xD83876` | `0xD86871` |
| Gamma | `50` | `0xD838AE` | `0xD85D8A` |
| DofEffect | `0` | `0xD838CD` | `0xD85FE7` |
| DofRange | `20.000000` | `0xD838EE` | `0xD86119` |
| DofFactor | `1.000000` | `0xD8390F` | `0xD861CD` |
| ShadowRendering | `1` | `0xD8392D` | `0xD86281` |
| DynamicLight | `1` | `0xD8394B` | `0xD8633F` |
| BillboardRendering | `1` | `0xD83969` | `0xD863FD` |
| LightMapQuality | `3` | `0xD83987` | `0xD864BB` |
| ObjectQuantity | `2` | `0xD839A5` | `0xD86579` |
| ScreenMode | `2` | `0xD839C3` | `0xD86637` |
| RefreshRateLock | `1` | `0xD839E1` | `0xD85C58` |
| EffectPerformance | `2` | `0xD839FF` | `0xD866F5` |
| ForegroundMaxFrameRate | `100` | `0xD83A20` | `0xD8692F` |
| BackgroundMaxFrameRate | `20` | `0xD83A41` | `0xD869E3` |
| RenderingDistance | `1000` | `0xD83A62` | `0xD86A97` |
| EnableOffScreenEffect | `false` | `0xD83A81` | `0xD86B4B` |
| StarFilterQuality | `2` | `0xD83A9F` | `0xD86BFE` |
| BloomQuality | `2` | `0xD83ABD` | `0xD86CB0` |

### Windows 上怎样做前后比较
- 固定分辨率、前后台状态、画质预设、客户端版本、地图、路线与镜头；使用玩家已有的本机离线环境。不把 Linux 的服务端延迟当成客户端帧时间。
- 原模板与新模板交替做至少 5 组同路线，从进程启动到大厅可点击，再到第一帧可操作。记录毫秒中位数、P95、P99，各组样本量、CPU/GPU/驱动、每分钟日志新增字节。前台和后台分开，首次与缓存后启动分开。
- 使用已有画面测试工具记录呈现间隔；用中位数/P99 帧时间而非把平均 FPS 当作 1% low。画质或功能变化则该组不可比较。当前这些项均为待实机验证。
- 离线复查可选命令（仅本机样本）：`python tools/audit-client-config.py --exe PATH/TO/JFZR.exe --profile PATH/TO/DefaultHigh.xml`。扫描器用 pefile 2024.8.26 与 Capstone 5.0.3 测过；两个依赖不是安装覆盖包的前提。

### PowerShell 范围
全套仓库有 8 个 .ps1。apply、rollback 和公共库保持旧版可用的 cmdlet、XML/.NET 文件 API；窗体查询和启动辅助脚本只在 Windows 的实际启动路径使用。分辨率测试显式传入尺寸，不要求桌面。测试脚本用当前宿主解析每个文件并核对 BOM 与 CRLF；回归在 Linux PowerShell 7.4.13 完成。**未在此环境实际运行 Windows PowerShell 5.1、cmd.exe、D3D9 或真实游戏画面。** Windows 上应使用 `powershell.exe -NoProfile -File tools/test-overlay.ps1`，而非以 pwsh 代替旧宿主。
