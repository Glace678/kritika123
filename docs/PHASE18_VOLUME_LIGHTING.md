# 第 18 柱：可执行体积光、真实软件 Vulkan 与原版地图变体证据

## 原版证据纠正了一个设计假设

真实 `DBList.xml` 的 `MapRenderTimeInfoPath` 选中 **90,866 字节** `/Database/MapRenderTimeInfo.xml`，SHA-256 `75959660bf02ec8e2b18b94ad6a3baa41eeae29b78b39476b0e5ecf81a17ed06`。这张表含 **15 个地图/扇区组合、34 个有日期、星期和日内区间的条件、34 个地图变体路径**。独立 XPath 按顺序、路径、日期和周几对照了全部 34 条。表内没有阳光方向、色温、雾参数、季节贴图或灯光曲线。34 个被引用的地图本体也未出现在这个已授权的小型明文资源包里；未去绕开保护读取它们。

例：以游戏本地日历输入 `Ep01Village01 / Sector01 / 2017-12-15 12:00:00`，确实落在冬季营地地图候选条件内部。新 `codex-map-render` 保留原始条件和次序，不猜当地图边界是否包含、同条件优先级或游戏时区。**本工程可以把原版地图选择作为溯源信息带进渲染；绝不会声称金色体积光就是原版太阳色。**

## 真正执行的两遍渲染

`zenith/optics/froxel_godrays.hlsl` 的两个入口都是实际 HLSL 片元。第一遍给指数深度视锥体素写入消光和 RGB 单次散射源：调用者提供介质、光色/遮挡、入射方向和各向异性 g，由 Rayleigh 与 Henyey–Greenstein 相位混合。第二遍沿观察射线按每个切片的实际米数积分透射率及源项，遇到每像素明确传入的不透明深度截断，最后附加透过介质的背景色。透射率为输出 alpha。不会改角色时钟、原始技能、系统亮度或游戏进程。

新 `render-froxel` 可吃调用者私有浮点场 `medium/light/direction_g/background_depth/clip`（禁 pickle），也可明确选择本项目**原创拱门教学场**。支持 `off`、`study` 16×8×16、`balanced` 32×18×16、`high` 96×54×32、`ultra` 160×90×64；这些是可选网格，不是各 GPU 已实测。off 不启动 Vulkan、不分配体素。软件预览会搬运中间图，不是游戏内实时内存路径，不承诺 RTX 耗时或手机功耗。工件目录有 `coefficients.npy`、`linear.npy`、`frame.png`、`report.json`；私有备份另存已复核的 PNG 和证据。普通染色与真实地图资产清楚分开。

## 真实执行与设备界限

- Linux x86_64，官方 Debian Vulkan 1.4.309.0-1 头文件，既有 GPU 工具保持旧 TemporalMain 默认入口和 512 边长限制；仅显式的体积光片元可用较大的有界数据图。设备实际自报 **SwiftShader Device (Subzero)**，是 CPU 实现的软件 Vulkan，不是 RTX、苹果或安卓设备。
- 同一构建编出两个 DXIL 容器、两份通过 `spirv-val` 的 Vulkan 1.1 SPIR-V、两份 MSL 源；原有五个 shader 入口不重复重编。Vulkan 真正运行两个新片元并读回；**未运行 DirectX 或 Metal，也没有 Apple SDK 编译**。
- 本轮一次 **0.472 秒**冒烟，2,048 个体素、4,608 个输出像素全部有限值，96×48 可见图，透射率范围 0.1099094…1；144 个无雾/近深度像素保持原 alpha=1，原创建模有 1,292 个受遮挡体素。独立 NumPy float64 闭式积分逐体素/逐像素复核：最大注光 RGB 差 **2.21×10⁻⁷ 以下**，最大线性 RGBA 差 **2.20×10⁻⁶ 以下**。off 模式在没有 GPU 工具路径时仍完成，0 遍、0 体素。
- 读回 PNG SHA-256 `cf3d4bf573a808d65905bd638574f7f04686d76553f971ed7ee3cea4f396d26f`，浮点最终图文件 SHA-256 `1f21df40e3f343cfc46053c0e659f548fc4683bf2c9b5ec84d488d6c9e9ed31e`。这里是一张原创教学图，不是原版主城截屏。物理 GPU 0 台，未判 G36–G38 或 S52–S54 通过。

## 复用命令

先运行 `tools/kritika_ctl.py codex-map-render --help` 选原版候选，输出到新的私有 JSON。用受信 DXC 编译 `FroxelInject` 与 `FroxelResolve`、已有 `Fullscreen` 顶点并明确指定本地 CPU ICD；真正执行入口 `tools/kritika_ctl.py render-froxel --help`。两个仓库的运维入口一致。独立对照脚本是 `tools/p18_froxel_smoke.py`。参数及照明积分的背景可参见 [Frostbite 作者的 SIGGRAPH 体积光课程](https://advances.realtimerendering.com/s2015/index.html)；本实现仅对本文列出的实际两遍负责。


## 五层平面辐射度级联与一次真实漫反射

`zenith/optics/radiance_cascades.hlsl` 的两个片元入口在同一 **SwiftShader Device (Subzero)** 上实际执行。输入是显式的平面线性自发光/占据、RGB 反照率，可使用调用者的两个浮点 NPZ 平面；本次为自有灯体、彩色挡板和完全封闭的隔间，**不是原版冰窟或人物技能效果**。原版日期表可随带来源，不作为光照系数。

- 软件实跑 64×32；5 层的探针格从近到远为 32×16、16×8、8×4、4×2、2×1，每格方向数依次 4、16、64、256、1024。每层真正产生 2,048 条辐射/透射区间，从远到近用 `L近 + T近 × L远` 合并。连接相邻探针与区间端点时查遮挡，网格射线同时跨过真正相交的角点，不用固定大步跳过薄墙。
- 第一遍求直接入射场；第二遍从面邻空气取第一遍入射场，用每通道反照率生成一次附加漫反射，再逐层传播。两次各五个级联、一次像素投影，共 12 遍真正的 Vulkan 片元。中间读回是独立验证程序的代价，不是 1.4 ms 级游戏内 GPU 路径。
- 创作测试的空旷处直接光峰值 0.70005；绿色表面相邻空气的绿色反弹净增最高 0.061324，比红色通道多 0.058307。完全封闭隔间的直接光峰值和含反弹峰值均为 0。**这些结论只针对该场景，不保证所有场景无漏光。**
- 独立高角度几何参考：35 个无障碍采样点，各向原场发出 512 条细步直接光线，与本实现直接光 RMS 差 **0.057317**，全黑基线误差 0.130368，最大单点差 **0.197499**。这有可量化近似误差，并非“精确光追”。1.987 秒的一次烟测含全部 12 遍和独立参考，不能拆解为真实 GPU 每帧耗时。
- 两个新入口均编有 DXIL、通过验证的 SPIR-V 和 MSL 源；仅 Vulkan 真跑。无 DirectX/Metal 实机，无 3D 深度世界/实际原版技能和 GPU 帧预算结果。对应的 G36–G38 仍未盖章。

使用 `tools/kritika_ctl.py render-radiance --help`；`off` 不开 GPU，`balanced/high/ultra` 选 3/4/5 层，`--bounces 0|1` 决定是否额外求漫反射。输出目录必须为新目录，保留 `direct.npy`、`linear.npy`、`frame.png`、`report.json`。源算法背景：[Alexander Sannikov 的 Radiance Cascades 原论文](https://github.com/Raikiri/RadianceCascadesPaper/blob/main/RadianceCascades.tex)；本工程的空间维数、阻挡连接与验证限制以本文为准。
