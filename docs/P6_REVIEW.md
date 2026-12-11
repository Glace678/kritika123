# P6 离线客户端覆层：复核入口

基线 `14c253b1adcd64b8bb7b9f0e5cf2440625349b7e`。本改动不发布商业资源、原始玩家配置、FXC 二进制或可执行文件；不改闭源引擎。**Linux 结果不是 Windows 图像、物理引擎或帧率验收。**

| 模块 | 可复核结果 | 尚未证实 |
|---|---|---|
| 粒子/Shader | 3 档编译器；支持松散目录、普通 ZIP、普通存储条目，识别原生 GKPA v4 索引。输入 4 份松散 ClientShaders FX，3 份本来就是 Linear，另 1 份没有该采样器。粒子双格式合成夹具验证保护引用和字节回滚。 | 源 ALPH 的 opaque-framed 模式只核实元数据，不解包保护记录。没有用数量假装看过内容。不承诺原生全量 Overdraw 或真实帧时改善。 |
| 物理/预设 | 60/120/144/165/240Hz × 60/90/120 固定步长 × 4 迭代 × 4 顿帧，等于 240 个确定性模型场景。4 个独立具名档，配置键须在工程目录内已有记录。 | 原版 PhysX 调度、单位、GPU 显存占用、Windows 实测不能由仿真推出。 |
| 骨骼 | 提供绑定到原始 SHA 和精确旧浮点字节的映射修复器、法线/权重/骨骼层级/调色板/四元数检查、含 skin/animation 的 GLB 导出，默认仅检查。 | 原始 MESH/BONE/ANIM 的未知版本不猜偏移；没有原生解码认证，不自动覆盖正式资源。 |
| 战斗 | 32 份真实动作表、490 个与职业及动作有明确关联的技能、376 次交叉验证的投射物引用。42 个 CRASH、57 个 EX 达到服务器标签发布标准。37 个原生动作/镜头/Lua 文件双次应用、双次回滚验证。 | 其余原始派生、抓取与默认取消时间语义不凭名字猜测。没有证据宣称重调了额外 31 职业收招。 |
| 启动器 | `--p6-health`、`--p6-combo --profile …`、`--p6-rollback --profile …`；独立 profile，保护个人配置；使用 32 位进程的实际虚拟地址计数告警。 | 3.5 GiB 是日志告警阈值，不是物理 RAM 使用量或地址空间无碎片保证。原生 Windows 本机还应执行 CSC/FXC 与 AB/BA。 |

## 使用

1. 在独立审阅目录先执行 `python tools/test_p6_assets.py` 和 `powershell -NoProfile -File tools/p6_master_verify.ps1 -SelfTest`。这不启动游戏。
2. Windows 全检查：`tools/p6_master_verify.ps1 -GameRoot E:\疾风之刃 -Database <只读测试库> -Fxc <WindowsSDK的fxc.exe> -Work <全新目录>`。输出复核用启动器到新目录；不会覆盖现有 EXE。为评估有证据的普通特效可传 `-ApprovedVisuals <私有路径与原始SHA的JSON>`。缺少 AOE 保护输入、存在未闭合的引用或曲线未知时不写资产。
3. 将已验收的编译输出放入 `kritika_test/p6-staged/{ultra-clarity,esports-144hz,cinematic-impact,combat}`，将已审核的本仓工具放在游戏根目录的 `client-overlay-repo`，用原有安装器安装源和 4 个具名档。运行新启动器明确选定的 `--p6-combo`/回滚入口；先回滚原档再切换。骨骼默认只检视，见 `model_viewer_upgrade/README.md`。
4. Windows 本机 AB/BA：`tools/p6_bench_ab.ps1 -GameRoot <游戏根> -Profile flagship-144hz-rtx -PresentMonExe <官方程序> -Destination <新目录> -Pairs 5`。返回单进程/交换链帧时间、尾部与内存；帧样本少于 1,000 时不报告 0.1% Low。请勿将该输出与固定步长模型混称硬件实测。


## R2：给 Windows 复审使用

- 只读扫描： python tools/p6_vfx_compiler.py --scan-candidates E:/疾风之刃/Resource --out E:/p6-review/candidates.json 。人工移除非装饰路径后，作为 build 的 --approved-visuals。以松散目录或正常可读的同布局 ZIP 为输入；未破解任何 ALP 不透明记录。Boss/AOE/warning/telegraph、三张控制表及可达特效仍不改；仅贴图/光标或不相关的不存在引用不拦截。新测试用任务所给精确结构构造50个粒子、13个模糊和1个 HLSL，检验双应用/双回滚，不声称持有 Windows 原件。
- 对照原 32 份动作表：新版识别组命令的 ChangeTime、StartTime 两种原生形状以及 27 个仅移动的组。对混合组（含条件攻击）、动画位移、时间哨兵或缺失结束证据一律逐条记录，不因想扩大覆盖就缩短。源表样本中没有符合不变量的新增战斗条目；两个有明确尾界的实验条目分别提前35、30 ms。可从 combat-feel-audit.json 查看逐职业窗口、原因计数、最终真实结果。数据库行优先；松散畸形 Projectile 文件逐文件记录错误。
- 新增 native FE126 解析入口： python tools/p6_skeleton_anim_engine.py --native-mesh <Mesh或目录> 。用 --bone、--attachment 核对挂点，用 --native-output <新目录> 安全修复，或 --glb <新文件> --png <可选PNG> 预览。布局/尾部不匹配时不改；未校对的 bind 变换足够做身份映射预览，不等于真实蒙皮动画。
- 启动器： KritikaLauncher.exe --p6-health --self-test-out <新JSON> 。报告四个 Release DLL 的存在与字节、CHECKED、LAA 与四个已装档等，不加载 DLL。缺文件退出7，预设错误／拒绝覆盖输出退出9。托盘 P6 子菜单只写下一次的 launcher-profile.txt，不改个人配置。Windows 验证入口 tools/test-p6-health.ps1 -LauncherExe <本次编译的exe>，第一轮本机结果不能替代第二轮新代码的实机验证。
- 物理：tools/p6_bench_ab.ps1 -Pairs 5 -WriteWhiteBoxTemplate <新JSON> 先生成清单，实测记录碰撞、浮空与击退之后以 -WhiteBoxInput 加入实跑，或用 -AggregateTrials <trials.json> -SummaryOut <新JSON> 离线合并。不观察的字段保持 null。聚合的是各轮分位的中位数，不冒充合并采帧；不足1000帧的 0.1% Low 为 null。固定步仿真始终单独作为模型保存。

如展开源码里有包含目标片段、能单独交给 FXC 的实际宿主，可给 Windows 主验传 -ParticleHost AppleMain/Shaders/<宿主> -ParticleEntry <真实入口> -ParticleProfile ps_3_0。核对 include 传递路径后，在空目录实编原版与覆层两套。源目录不写；没有宿主或编译器时只能准备/审计，槽数没有时为 null。[FXC 参数文档](https://learn.microsoft.com/en-us/windows/win32/direct3dtools/dx-graphics-tools-fxc-syntax)。
