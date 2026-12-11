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
