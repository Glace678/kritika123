# 独立六向烟光工作台｜三维输运、投影和交互重照

**玩家现在可以做什么：**在本机穹极工坊打开“六向烟光工作台”，转动主光方向、切换前光／逆光或前景遮挡，观察同一团烟光照分布的变化。页面展示自己生成的烟雾，不读取、不写入也不接管原版角色或技能。操作见后面的两条命令。

## 实现链路

1. 数组严格按 z,y,x，密度、温度和压力在单元中心，三分量速度各位于其对应面上。半拉格朗日预测/回溯做 MacCormack 修正，再夹到实际回溯位置八个供体的极值。显式粘性、热量浮力和围绕旋涡强度梯度的涡量约束都进入独立三维步。封闭外壁的法向面速度为零。可选 24×16×24、40×32×40、64×48×64；本次实际执行最后一档。**当前域是固定局部规则网格，并非已集成的游戏角色稀疏滑窗。**
2. 离散散度与压力梯度共用同一 MAC 面。三层 V-cycle 使用加权 Jacobi、八格均值限制、三线性延拓和 Neumann 边界最粗层 DCT；压力零均值，残差达标就停。代码位于客户端 `tools/common/p18_fluid_transport.py` / `p18_fluid_pressure.py`，无多线程超配。
3. 从三维密度沿 ±X、±Y、±Z 积分树立六张入射透射图，再沿镜头按前向累计透射和单元消光预乘，烘成两张 RGB 卡与 opacity/光学重心深度/热量。这里的“六向”不是把二维法线随便乘一个颜色，也没有把二维卡说成逐像素实时解流体。
4. 两个自写 HLSL 入口 `SixWayShade` 和 `SixWayResolve` 编成 DXIL、通过验证的 Vulkan SPIR-V 和 MSL 文本。前者按光向符号选六面，用方向余弦平方重照；按场景深度与卡深做软过渡。可选半分辨着色后深度双边放大，跨大的前后景跃变不混。另一模式支持全分辨率直接着色；以下量化数据仅来自半分辨路径。
5. `p9_workshop.py` 的固定同源路径 `/zenith/volumetric/` 加载工程自制的 9 通道 8 位预览图（真实烘焙值），工坊顶层组件有可点击入口。图集须显式给出独立 SHA-256；未加载时提示缺少输入，不生成占位数据。已验证的浮点 Vulkan 路径与浏览器 Canvas 量化预览是不同实现。

## 实测边界与缺口

|项目|实际结果|
|---|---|
|CPU 三维输入|64×48×64 = 196,608 体素，1 个物理步，粘度 0.025，最大分量 Courant 0.08693|
|压力投影|5 个三层 V-cycle，散度 L∞ 0.03485354 → 0.000002100；独立相邻面差分 0.000002100，封闭壁法向流量最大 0.0|
|数值取舍|密度质量相对变化 -0.013375%，不是守恒平流；本次浮点有界、未生负值；CPU 物理单步 1.204 秒，**没有达到或证明 260 微秒**|
|六个方向|5 个不同像素以逐深度独立积分比对，峰值差 1.11e-16；相反方向之间的最大实际差 0.397162|
|真实 RHI|SwiftShader Device (Subzero)，两遍软件 Vulkan；全画面 12,288，昂贵六向着色执行 3,072 像素，是四分之一面积，不等于四分之一总耗时|
|边缘与数值|遮挡前景 2,575 像素，读回 RGBA 泄漏峰值 0.0；71 个可见软过渡样点；与独立 CPU 光照参考的最大差 1.18e-07|
|实际界面|Chromium 156.0.8078.159 点击了工坊链接、前光、逆光和遮挡开关；截图中 29,519 个像素通道最大变化 >5/255，画布局部截图 45,761 字节。系统 chromium 包装脚本指向不存在的程序，续用工程内 Debian 沙箱浏览器；没有重新计算物理或重新编译。浏览器部分 5.338 秒。|
|可恢复|工程生成的 Vulkan PNG SHA-256 `e1e6cd2eaff3aec96def9f6b27933c3b311d3904137ae4cd55136b6319215506`；可重新交互的 27,660 字节图集 SHA-256 `ec9e1074a6d8e1da656b9cca54dca89953f6844c35d3b9fae48064ef17efd337`，均与测量写入私有恢复白名单|

不是 32 职业原版效果、Blender 制作验证、实体显卡或手机功耗；不代表原游戏的 GPU 运行时间、3A 观感或正式设备的透明填充压力。不替换原音/表/技能。原版接线仍需合法提供相应原生资源和可运行平台。

## 复现

先用正常项目工具编好自写 HLSL 的 `sixway-shade`/`sixway-resolve`、既有全屏顶点程序与 `tools/zenith_vulkan_temporal/draw.cpp`，再指定本机软件 ICD。所有路径由操作者本机选择，不从网站接受可执行输入。

```sh
python tools/kritika_ctl.py render-sixway --grid high --steps 1 --shading half \
  --runner "$DRAW" --vertex "$FULLSCREEN_SPV" --shade "$SIXWAY_SHADE_SPV" \
  --resolve "$SIXWAY_RESOLVE_SPV" --icd "$SOFTWARE_ICD" --output ./new-sixway
python model_viewer_upgrade/p9_workshop.py --port 0 \
  --p18-sixway-atlas ./new-sixway/workshop.sw6 "$INDEPENDENT_ATLAS_SHA256"
```

其他终端模式：`--grid mid` / `study`，`--shading native`，`--light X Y Z`；不能把默认场景当作原版技能。算法背景：[Selle 等二阶 MacCormack 平流](https://www.andyselle.com/papers/7/)、[Bridson 的计算机动画流体课程](https://www.cs.ubc.ca/~rbridson/fluidsimulation/)、[Unity 官方的六向光图说明](https://unity.com/blog/engine-platform/realistic-smoke-with-6-way-lighting-in-vfx-graph)。本次代码和结果为本工程自写自测。
