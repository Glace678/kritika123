# P20｜步迹对照室：独立步行观测、可复现的匹配与真正的旁路

**状态：部分实现，不是原版动画接入，也未达到大库 20 微秒验收。** 这是已有工坊中的可操作观察室与可重用的独立运行库，不是承诺画质的演示截图。没有更改游戏动作、取消、命中窗、帧时钟或网络协议。源、候选、合适与否同时可见。小样本跑得快，不说明大角色库更快。

## 用到什么／没用什么

- 数据均来自 [OpenSim 官方模型与示例仓库](https://github.com/opensim-org/opensim-models)，版本固定为 `d9b05d470b1a481c222372c85b75772faf8f7792`。索引为 [Rajagopal 公布的步行](https://github.com/opensim-org/opensim-models/blob/d9b05d470b1a481c222372c85b75772faf8f7792/Pipelines/Rajagopal/ExpData/motion_capture_walk.trc)（251,940 B，SHA-256 `fb2757ff812c6cc18d942aba7e9f9acfb3d921fd2d4ccafd5fdf47bb90aaa50e`）；独立留出来自 [Gait2392 示例](https://github.com/opensim-org/opensim-models/blob/d9b05d470b1a481c222372c85b75772faf8f7792/Pipelines/Gait2392_Simbody/subject01_walk1.trc)（209,181 B，`b7ff1d0fee39a6b035f898b38c55d4f58ac3c941be5f83c3b4849e9bc5f9aad4`）。输入只在本机用于校准；公开仓及私有备份均不含原始跟踪记录。
- 公开步行不是《疾风之刃》的动作授权或原版参数。已准许的原资料里，仅看到原动作登记，不等于有可直接读取的匹配帧。在已核的原始普通运行资源容器中，没有可直接作为该模块输入的动画轨道。无需和不会探测受保护内容。
- 普通 TRC 的 X/Z 地面、单位换算与真实时间戳都在边界处理。胸髋未按各节段质量加权：本实现使用 ASIS/骶骨中心，**它是骨盆质心代理，不是全身质心**。左右脚跟的观测不是整身骨骼旋转。跨片不补帧，缺失行影响整段未来窗口，该窗直接退出。

## 真正运行的路径

1. `tools/common/p18_motion_features.py` 由 0.2/0.4/0.6 秒的局部根位移 6 维、局部朝向 6 维、左右脚跟速度 4 维、骨盆速度 2 维生成 18 维行。实际采样分别 100 和 60 Hz。检测到 60 Hz 源时间仅精确到毫秒；改为允许相对整段时钟最多半毫秒四舍五入，**不是**用松阈值积累漂移或重采样。实测最大差 0.3334 ms。两段皆无需插补。
2. `engine_physics_next/zenith_motion_match.{h,cpp}` 创建期保存归一化行与平衡 KD 树；最大跨度切分，确切距离下界剪枝，等价代价按原 clip/frame 号确定。树不变；查询不进行动态分配。接入方明确传入非战斗状态才求候选。未知和战斗直接退出且不修改调用者既存输出；没有都适用的默认角色替换。
3. `zenith_motion_transition.cpp` 接原偏差、速度、加速度，五次函数在终点衰减到三个零。由 Bézier 控制点同序作无穿越的充分条件。四个脚跟局部分量在同一个 80–220 ms 窗内同时满足才接受。可证明的曲线不是必要条件：拒绝可能是保守，不硬改导数以抬高通过率。只显示的隐式临界阻尼微倾与角色根、实时碰撞完全隔离。
4. `tools/kritika_ctl.py motion-room` 是第 24 个可执行子命令；同级双仓时服务端已有受限桥原样透传。工坊从 `/zenith` 进入“步迹对照室”，移动滑条直读原帧编号，选择战斗或未知即回到原片。页面只能改变样本编号和明确状态；不能选择或下载本机文件。

## 实测数据，不把不足藏在百分比里

|证据|测量结果|解读|
|---|---|---|
|独立真实片段|索引 238 原始帧／177 有效窗，100 Hz，覆盖部分根位移 2.213 m；留出 151 帧／114 窗，60 Hz，仅 0.0315 m|采集条件不同，不宣称同人物或原版片|
|确切 18 维近邻|114/114 与独立 NumPy 全表穷举原帧一致；代价最大差 `4.55e-13`|但只有 2 个不同候选。每次走完了 177 个树结点；这不是良好的动作覆盖|
|主机 call（含 Python ctypes）|177 行库：P50 **2.654 µs**，P95 **3.112 µs**，最大 **24.809 µs**|不能写“每次小于 20µs”|
|受控重复扩展库|8,192 行、128 个查询，P50 **43.497 µs**，P95 **180.301 µs**，最大 **2,029.754 µs**；另 16/16 抽查与穷举一致|**20 µs 大库门槛未过**；复制加噪是合成压力输入，不是 8192 个原版动作|
|真实过渡|114 次里 1 次四分量共同接受、111 次导数不兼容保留源、2 次边界无邻帧保留源|没有把 113 次拒绝包装为自然切换；当前数据不适合直接用于生产|
|解析五次边界|64 个有效病例、2,624 次采样，独立多项式终点 P/V/A 最大残差 `1.50e-12`，起始误差 `5.69e-14`，反向步 0；逆向速度样例明确暂缓|这是标量与脚跟平面实测，不是全身动画实测|
|微倾与旁路|24/30/60/120 Hz 下 0.1 rad 步进均无过冲，24 Hz 的 1.5 秒末误差 `1.23e-11 rad`；战斗/未知保留宿主 24 B 哨兵输出|非实际游戏帧记录；未实现原版整身死亡布娃娃接管|
|构建和工坊|Linux x64 原生；Win32 PE 与 Win64 PE 每个均有 6 个明确导出，未在 Windows 执行。Chromium 156 真打开工作台，从观测帧 2 移至 115，再看到同一帧的战斗旁路；未知 API 同样不查询|工具系统 Chromium 启动器指向缺失文件；重用已安装独立 Chromium 后成功。含失败首启在内合计冒烟 10.357 秒。无 Android/iOS/Windows 实机与 GPU 结论|

Linux ELF `43c02756ee29c8174505be5e4ee98366ab57ba21701ffc4b90ef4d4919804ee8`（38,368 B）；Win32 `92158f0f3482246780e5425d80e781f6dcf9cbcc56b02bf8b7896a46076ce023`（721,767 B）；Win64 `aed6f53fad16ff19ce824a42cad6c054769509e5212d80ee20e8d68bfbb5c43a`（738,201 B）。三件都是自有、正常独立库，不是加载器。

## 可重复运行

在配对客户端特性检出目录准备外部普通非战斗 TRC 和可信摘要，不使用游戏安装目录：

```sh
mkdir -p /tmp/p18-motion
make -j2 -C engine_physics_next OUT=/tmp/p18-motion motion-match
make -j2 -C engine_physics_next OUT=/tmp/p18-motion MINGW_BIN=/your/mingw/bin motion-match-windows
python tools/kritika_ctl.py motion-room --library "$LIB" "$LIB_SHA" --index "$TRAIN" "$TRAIN_SHA" --observe "$HOLD" "$HOLD_SHA" --row 13 --mode walk
PYTHONPATH=. python model_viewer_upgrade/p9_workshop.py --port 0 --p18-motion "$LIB" "$LIB_SHA" "$TRAIN" "$TRAIN_SHA" "$HOLD" "$HOLD_SHA"
python tools/p18_motion_witness.py "$LIB" "$LIB_SHA" "$TRAIN" "$TRAIN_SHA" "$HOLD" "$HOLD_SHA" --out /tmp/p18-motion/proof.json
```

仍缺：通过正常授权接口提供的原非战斗骨骼/片段库、角色姿势与注册动作逐项映射、真实体型/步态覆盖、全身脚锁和死亡被动体真实接管、生产规模最坏时间和每台实机帧／功耗。绝不让本台工作站的测量替代它们。
