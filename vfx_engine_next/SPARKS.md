# 离线地形火星：自有粒子演示器

【模块职责】沿用四类粒子、144 Hz 半隐式速度积分和旧文件格式。显式选择本模式时，以本地只读高度格替代无地面演示，并输出主火星与二次火星的投影四边形。

【上游入口与下游输出】`curl_trails.py` 加载独立 C 库。每帧可从 `Particles.ground.frame` 取当前投影，`display.npz` 保存最终帧，`vfx.json` 保存场地、累计事件、帧数与粒子计数。未提供地形选项时不装载新库，原运动、丝带及文件格式保留。

【线程模型与不变量】库不持有输入指针，调用线程独享输出区，无步内堆分配。C 函数使用默认 cdecl，数组不可重叠。负状态意味着整批未提交，须丢弃工作区，不能用最后一次有效位置假冒本次反弹。

【安全修改指南（供人类与轻量 AI 阅读）】保留完整波场、尾部标量、微火星和失败条件。勿把测试发射点、演示透视、面向点的地形约定，称为原版场景、GPU 出图或技能接入。

## 启动

在自有客户端源码根目录执行。以下目录为调用者新建的源码外目录，`MAP` 必须指向已授权的完整地图。示例发射点只适用于已测训练地图。Python 环境需 NumPy，地形解析复用仓库内只读 SB4 解码。

```sh
mkdir -p "$BUILD"
g++ -std=c++20 -O3 -Wall -Wextra -Werror -ffp-contract=off \
    -fno-fast-math -fno-associative-math -fPIC -fvisibility-inlines-hidden \
    -shared vfx_engine_next/terrain_sparks.cpp -o "$BUILD/libterrain_sparks.so"
python3 -B vfx_engine_next/curl_trails.py "$BUILD/demo" --seconds 1 --seed 613 \
    --ground-map "$MAP" --spark-origin 90 75 --spark-library "$BUILD/libterrain_sparks.so"
```

不要全局加 `-march=native` 或宽向量选项。仅 GCC x86-64 非 Windows 目标在运行环境同时提供 AVX、AVX2、AVX512F、AVX512DQ 时进入隔离的整八组；其他路径走标量。用 `-DZSP_SCALAR -fno-tree-vectorize` 可构建独立对照。32 位 MinGW 用 `-mno-rtd -msse2 -mfpmath=sse` 与同目录 `terrain_sparks.def`；这不证明 Windows 原机已运行。

## 几何、噪声和输出约定

- 坐标为旧演示器的横向、纵深、向上，即地图世界坐标 X、Z、Y。用高度样本的首行首列为横纵原点，格内沿 (1,0) 到 (0,1) 拆成两面。各类发射点在横向相隔 3 米；世界放置为演示配置。地图原始对象、室内上层、人物外壳均未导入。
- 势场为三个时间平移、频率逐次翻倍的三维 Simplex 噪声，加四处环向势。沿三个轴以 1/32 米作对称差分再取旋度，散度复算须用同一差分间距。无散度仅指该旋度速度场，不涵盖重力、牵引、阻力等合力。
- 每个物理步先更新速度，随后以线段推进。横、纵、对角三簇整格线把路径划为分段一次间隙，逐段算最早接触，不能只看端点。单次查高常数成本，每段工作量随穿越格线数增加。恢复系数 0.48，切向冲量上限为法向冲量的 0.25 倍。接触只允许有界浮点修正，无法裁定、初始埋地或离开地图均拒绝。
- 主火星满足反弹损失阈值时发出短寿命次级火星，初动能不超过等质量主粒子接触损失的四分之一。次级使用相同地形，不再递归发射。演示不控制原版动作和角色。
- `spark_pixels` 为 N×4×2 投影顶点；`spark_length=max(0.75,0.95×|spark_velocity|/144)`，长度单位像素。透视为 1920×1080、焦距 840 像素、观察点 (4.5,−7,0)。`spark_primary` 是主火星数，余项为二次火星。只验证点轨迹与四边形投影，不表示已完成像素级场景深度消隐。

## 独立验证

改动前以 `--seconds 1 --seed 613 --motion --raster` 生成一份未启用地形的只读输出作为 `BASELINE`。完整复验另需 仓库核验所需的 Python 依赖、可用 C11/C++20 编译器、MinGW i686 和二次独立地图采样清单。

```sh
python3 -B tools/zenith_physics_tests/spark_check.py \
    --map "$MAP" --selection "$SELECTION" --inventory "$INVENTORY" \
    --baseline "$BASELINE" --output "$FRESH"
```

提供 `--reference` 时只接受此前通过同套实验且尚未引入宽向量的编译目录。保存独立九进程计时、每帧位置与投影摘要、每图结果、负例及原始退出状态。未提供时仍有当前版与强制标量各三轮。计时边界为一帧全批 `Particles.advance`，含数值运动、地形、次级及投影，不含磁盘和画面渲染；144 Hz 指模拟步频，不等于主机达到 144 FPS。
