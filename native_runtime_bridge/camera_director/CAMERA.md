# 本地视口、练习回放及数值标签

【模块职责】为自有场景提供镜头避障、构图、运镜排程、表面消隐和数值标签批次。
【上游入口与下游输出】宿主提交三角面或高度网格、视点与时间；消费镜位、投影、曝光位图及标签图元。
【线程模型与不变量】场景加载后只读，各视口单写。所有接口采用 C 调用约定，坐标以米计，角度以弧度计。
【安全修改指南（供人类与轻量 AI 阅读）】不要把空场景、编译或离线呈像当成原游戏体验。原始资源不随模块分发。

## 调用关系

`engine_physics_next/zenith_bridge.h` 引入公开结构和声明。C++ 入口在
`engine_physics_next/zenith_camera.cpp`；构建 `make -C engine_physics_next -j1 OUT=/新建目录 ultra`。
客户端统一命令注册器和直接执行 `python3 tools/zenith_physics.py` 使用相同的分派函数。
下述命令举例从客户端仓库根执行，`LIB` 指向刚构建的 `libkritika_physics_next.so`。

### 视角与遮挡

```sh
printf '%s' '{"frames":[{"first":[90,2,75],"second":[93,3,76],"focus":0.3}]}' |
  python3 -B tools/zenith_physics.py camera --library "$LIB" --map "$AUTHORIZED_MAP"
```

- `kpu_camera_create` 复制宿主给出的世界三角面和可选行主序高度网格。+X 右、+Y 上、+Z 前。X、Z 坐标从 0 起，网格步长分别为 dx、dz。高度网格按 (1,0) 到 (0,1) 的对角线拆成三角形；网格下方视为实心。洞穴或不同剖分须显式给面。普通三角面视为双面薄片，不推断封闭内外。
- `kpu_camera_cast` 在指定区间返回半径球首次接触分数。零半径是射线。包围盒只作筛选；面内点、三条有限棱、三个顶点分别求交。未提交的物件没有碰撞，地图实例的全尺寸、偏移、缩放与变换均需由宿主另证。
- 首帧清零 `KpuCameraPose`；其后不可丢失历史 `fit`、`velocity`、`slide`。 `kpu_camera_step` 先做 16 束黄金螺旋探测，再做半径 0.28 的锚点至新机位、旧机位至新机位球扫。若走到细柱另一侧的直线被挡，先缩小角位移而非穿过障碍。
- 返回 1 才提交本帧；−1 非法参数，−2 锚点附近无足够净空，−3 找不到连续安全过渡，−4 锚点或原机位在高度场之下。不可把失败帧作为安全帧；宿主暂停或显式切换取景，不能随意清空历史掩盖跨墙。
- `flags` 按位：1 受阻，2 侧向导引，4 硬限位，8 投影安全，16 近距消隐，32 角步受限，64 反求收臂目标。硬限位与平滑通过必须分开记账。临界阻尼闭式积分快收 42、慢放 5.5 rad/s，目标穿越时保留速度。1/ω 是时间常数，不是 100% 就位时间。
- `focus=0` 为单点；双点范围 0.22 至 0.38。预测器只用当前画幅需求与上次留存值，不读取未来帧。垂直画幅按水平视场和宽高比换算。安全框为未裁剪画面 X=[0.16,0.84]、Y=[0.18,0.82]，投影原点在左上。
- `kpu_camera_noise` 产生 8×8 R8_UNORM 秩纹理；`self_fade.hlsl` 的 SelfFade 只供主角自身材质使用。由宿主设 `ArmLength`，不要覆盖场景后处理。停止所有读者后调用 `kpu_camera_release`。

### Windows 本机相机契约验证

从客户端仓库根目录，在已初始化 MinGW-w64 的 PowerShell 中运行。共享库和可执行文件仅写入临时目录；同一个入口验证镜头臂、沿墙避障及异常时间步，失败以非零退出码报告。

~~~powershell
$out = Join-Path $env:TEMP "kritika-camera-contract"
New-Item -ItemType Directory -Force $out | Out-Null
g++ -std=c++20 -O2 -Wall -Wextra -Werror -I engine_physics_next -I native_runtime_bridge/camera_director -shared engine_physics_next/zenith_camera.cpp "-Wl,--out-implib,$out/libcamera.a" -o "$out/camera.dll"
if ($LASTEXITCODE) { throw "镜头库未编译成功" }
g++ -std=c++20 -O2 -Wall -Wextra -Werror -I engine_physics_next -I native_runtime_bridge/camera_director native_runtime_bridge/camera_director/l168_camera_arm_verify.cpp "$out/libcamera.a" -o "$out/camera-check.exe"
if ($LASTEXITCODE) { throw "相机验证器未编译成功" }
& "$out/camera-check.exe"
if ($LASTEXITCODE) { throw "相机契约验证失败" }
~~~

### 双人回放

```sh
printf '%s' '{"uids":[311,721],"frames":[[1,2],[1,2]],"camera":{"origin":[90,2,75],"viewport":[1280,720]}}' |
  python3 -B tools/zenith_physics.py duel --library "$LIB" --map "$AUTHORIZED_MAP"
```

练习时间轴提供两位参与者的真实本地状态。origin 是宿主在练习室中选择的虚拟原点和视点高度，不能代替地面或角色站立高度。只有传入 viewport 时启用跳字。每次以实际 HP 差量生成普通白字，不从请求次数、动作名称或点击推断。修正最近 10 帧内的历史时，一同恢复镜位和跳字状态，按修正区间重新提交。没有 camera 选项时保留既有 `duel` 输出。详见 [双人练习接线](../../zenith/physics/ARENA.md)。

### 连续运镜

```sh
printf '%s' '{"knots":[[1,0,0,0],[1,0,0,0],[0.8,0,0.6,0],[0.8,0,0.6,0]],"pivot":[0,2,0],"arm":3,"seconds":0.35}' |
  python3 -B tools/zenith_physics.py shot --library "$LIB"
```

`kpu_camera_shot` 的入参句柄须为空；成功后用 `kpu_camera_sample` 在 [0,seconds] 取样，结束后调用 `kpu_camera_cut`。四元数为实部在前的单位四元数，中间两点是这一段的起终姿态。Shoemake 切线为左右相对转角对数和乘 −1/4 后取指数。外层以 `2u(1−u)` 插值两条球面轨。本段固定锚点与臂长，不把动态角色行为当成预知轨迹。

用 `u=35t⁴−84t⁵+70t⁶−20t⁷` 重定时，一至三阶端导数均为零。归一化时间分成 64 个闭区间，用各自极值界而非点采样代替全程约束。设基线与导轨为 A、B，体角速度为 a、b，相对 C=A⁻¹B。相对角速度 `v=b−C⁻¹a` 满足 `|v'|≤|a||v|`、`|v''|≤|a||v|(|a|+|v|)`。SO(3) 右雅可比为旋转矩阵的区间平均，逆雅可比谱范数上界为 `θ/(2sin(θ/2))`。传播至复合旋转，再取体导数、世界角速度二阶导数和起始局部旋转对数三阶导数的保守界。分支无法持续判定时拒绝。上界 J 本身用双精度和余量，不是形式化浮点区间证明。

对给定的 J，请求时长必须在 [0.001,120] 秒。以正双精度数的位模式为序，在闭区间内查找不小于请求且满足 `1799 × 秒³ ≥ 10 × J` 的最小值。正规数尾数为 53 位，整数乘积最长 170 位，192 位整数比较精确处理等号和相邻值；零和全部次正规上界均被最短片长覆盖。若 120 秒仍不足则拒绝。该步骤不调用平台三次根，不将可能偏低的一次浮点舍入当作安全下界。

128 个视线区间用中点扩张球包住整个时间段，径向额外半径 `arm × speed_bound × Δt / 2`。这比只测离散关键帧保守。遮挡即拒绝，不在拍摄中突然绕行而破坏限值。不能由此推断真实玩家舒适度。

### 标签与字体

```sh
printf '%s' '{"viewport":[1280,720],"steps":2,"labels":[{"anchor":[640,360],"size":[90,26],"lifetime":1,"serial":3,"style":25,"value":600}]}' |
  python3 -B tools/zenith_physics.py labels --library "$LIB"
```

`kpu_hud_relax` 每次推进一个布局步骤。每步最多 64 个活跃标签，序号唯一，调用方负责更新时间和移除寿命已到期的条目。只在尚有重叠时投影到全屏可行格；不是仅凭库仑力就能保证无重叠。格点装不下时返回 −2，不改变输入，不删字。 `kpu_hud_batch` 以权威数值和已排版标签生成图元，容量预留每标签 21 个。色值格式 0xRRGGBBAA。 `kpu_hud_atlas` 生成 352×48 线性 RGB8 纹理，10 个原创七段数字加角标。`caption_msdf.hlsl` 的 Caption 使用线性钳位采样与预乘 Alpha；颜色由各图元提供。代码没有引入商业字体。

## 独立验证

```sh
python3 -B tools/zenith_physics_tests/camera_check.py \
  --output "$NEW_DIR" --selection "$SELECTION" --inventory "$MAP_CATALOG" \
  --parser "$AUTHORIZED_PARSER" --touch "$TOUCH_RECEIPT_DIR"
```

需 Python、NumPy、SciPy、G++20、i686 MinGW、DXC、SPIRV-Cross、glslang、EGL/GLES 和经授权的私有输入。运行前冻结清单及源树，原件只读，构建目录必须为空且位于仓库外。三次冷进程保留所有时延；每个子指标独立读数。若任一活体标记在指定位置处于地表之下、计时超限或校验失败，脚本给出非零退出，不人为补齐。

### 贴墙时的动态锚点与逐位主材质

此前移动头部会使下一步几何臂长突然缩短，即便前一帧末速足以平滑制动也可能进入硬限位。
现在只在原先即将触发硬限位时反求目标。记 L、v 为上一帧长度和速度，Δ 为间隔，
x=42Δ，g=1−(1+x)exp(−x)，C 为测得的安全长度上界。
用 L−(L−C+vΔexp(−x))/g 作候选，夹到 [0.002,C]。
仍用分段闭式积分器、视线与镜位双球扫验证，返回实际速度，标记位 64；此时 limit 是积分目标，
不是实际碰撞位置。不可达时保留原来的硬保护位 4 或返回失败，禁止以置零历史抹除硬保护。
非线性宿主自插值不可由两端和固定弦球扫证明。

可选参数 self_fade 可同时用于 camera 顶层和 duel 的 camera 对象：

```json
{"frames":[{"first":[0,1,0],"length":0.75}],"self_fade":{"height":720,"origin":"bottom-left"}}
```

成功时取 camera 的 image.self_fade 或练习结果帧的 self_fade。选择 self_fade.hlsl 的
SelfFadeMask，按 b1 的 std140 / HLSL 常量缓存顺序提交 words 的 4 个无符号 32 位字：
原生 frame.fade_mask 的低半、高半、完整帧缓冲高度、原点位。左上为 0，左下为 1。
输入 height 在 1 至 32768；原点为 top-left 或 bottom-left。按全屏绝对像素寻址；
只绑当前观察者自己的目标材质，不对场景、前景或其他对象全局应用。
旧 SelfFade 的浮点臂长入口仍保留。单精度常量不能区分跨过同一秩阈值的相邻双精度值。
不要先用 JavaScript Number 或 float 读取完整 64 位遮罩再拆字。

```sh
python3 -B tools/zenith_physics_tests/face_check.py --cold "$COLD" --reference "$OLDER_COLD" \
  --selection "$SELECTION" --capture "$FACE_MANIFEST" --identity "$OPTICS_RECEIPT" \
  --parser "$AUTHORIZED_PARSER" --output "$NEW_DIR"
```

其中当前和回归参照均取自独立 verify.py 冷编目录。参照须为修正前、可复现移动锚点硬复位的版本。
专项只核对授权脸部局部姿态与同源头轨迹，在训练地形合成贴墙条件下以 GLES D24 逐层差分。
保留蒙皮依赖以外的非有限字段计数；未验证完整头壳、服装、原生贴图、主机渲染或游戏集成。
时间为多遍验证含读回，不是原生单帧耗时。
