# 独立衣物求解性能对照

先分别对基线和候选执行 `make ultra OUT=<绝对新目录>`，不要复用产物。使用同一个本仓 `tools/zenith_physics_tests/fabric_timing_witness.cpp`，用各自的 `zenith_bridge.h` 和动态库生成两个证据程序。链接时直接传动态库的绝对路径，并与 `Makefile` 的 `STRICT` 保持严格一致（`-ffp-contract=off -fno-fast-math -fno-associative-math`），同时通过 `-Wl,-rpath` 绑定自定义产物目录，避免运行期误加载其他目录或 `PATH` 中的同名动态库；换用相同名的另一编译产物不构成复验。

```sh
g++ -std=c++20 -O3 -ffp-contract=off -fno-fast-math -fno-associative-math -Iengine_physics_next \
  tools/zenith_physics_tests/fabric_timing_witness.cpp "$BASE_LIB" -Wl,-rpath,"$(dirname "$BASE_LIB")" -o "$WORK/native"
g++ -std=c++20 -O3 -ffp-contract=off -fno-fast-math -fno-associative-math -Iengine_physics_next \
  tools/zenith_physics_tests/fabric_timing_witness.cpp "$NEW_LIB" -Wl,-rpath,"$(dirname "$NEW_LIB")" -o "$WORK/candidate"
(cd "$WORK" && python3 /本仓/tools/zenith_physics_tests/fabric_paired_timing.py "$POSES" "$CPU" > summary.json)
```

> 说明：若产物与可执行文件位于同一自定义 `OUT` 目录，也可按 `Makefile` 约定使用 `-L"$OUT" -lkritika_physics_next -Wl,-rpath,'$ORIGIN'`。

支持小端 Linux 和 Windows 11。Windows 将两组程序各放在独立目录：`native/fabric_timing_witness.exe`、`candidate/fabric_timing_witness.exe`，各自的 `kritika_physics_next.dll` 与 EXE 同目录。用 MinGW-w64 将已有 `fabric_timing_witness.cpp` 与各自 DLL 链接，仍使用上述三项严格浮点选项；随后在共同父目录运行同一个 Python 驱动，无需 `taskset`。驱动在喂入姿态前固定子进程 CPU 并读回掩码，结束后还原读进程掩码；普通和 `python -O` 均核对完整逐帧状态。POSES 是只读、获准使用的 481 个连续自有 `KpuFabricPose` 记录；按 C 布局依次排列，每条 20 个三轴关节点、三轴风和横滚（double）。CPU 必须是允许范围内、有不同核可用作读出的逻辑核。三组顺序交替，保留每帧未取整耗时和状态哈希，禁止只记最快的一次。文件已存在则失败，保持证据不被覆盖。

使用 `-DZENITH_FORCE_SCALAR` 重新构建候选可验证无 SIMD 退路。独立连续碰撞证据另用当前 `tools/zenith_physics_tests/fabric_oracle.py` 与现有 `fabric_check.py`；不能用较快的时长替代几何和状态校验。

## 240Hz 整数微步、防死亡螺旋截断、瞬移与 NaN 契约

- **240Hz 整数微步累积器**：衣物求解器固定以 `KPU_FABRIC_HZ = 240`（每微步 `1/240 s`）推进。`kpu_fabric_due(model, frame, fps)` 接受 `fps ∈ [30, 240]` 且 `frame <= fps * 86400`，以整数除法计算目标微步 `target = frame * KPU_FABRIC_HZ / fps`，返回 `target - current`（`current = model->garment.now.steps`）。在 30/60/120/144/240 FPS 下喂入同一 240Hz 插值姿态序列，到达相同微步时刻时输出逐字节一致的 `KpuFabricFrame`。
- **防死亡螺旋截断（> 8 微步 / 约 33.3ms 返回 `-1`）**：当 `target < current` 或 `target - current > 8`（超过 8 个 240Hz 微步，即约 `33.33ms`，包含 500ms 卡顿尖峰导致需求 120 微步的场景）时，`kpu_fabric_due` 直接返回 `-1`；同时 `kpu_fabric_advance(model, poses, count)` 对 `count == 0` 或 `count > 8` 亦返回 `-1` 且不修改内部状态。上游调用方收到 `-1` 后不得强行提交超大微步批或无限追帧，应重同步时间基准或在必要时以最新合法姿态重建实例（`kpu_fabric_release` + `kpu_fabric_create`）。
- **高速瞬移钳制包络**：`Body::fit` 允许角色原点位于 `|origin| <= 100000 m` 范围内；单帧高速瞬移（如 50m 传送）时，`State::inertiaNodes` 与 `State::inertiaDirectors` 会分别将根部牵连加速度钳制在 `120 m/s²`、非锚点单微步位移钳制在 `0.12 m`、杆标架单微步转角钳制在 `0.3 rad`，保证输出网格与应变全有限（无 NaN/Inf 爆散）。
- **NaN / Inf 姿态拒绝**：`Body::fit` 严格校验 `origin`、`up`、`right`、20 个骨骼标记、风速与横滚角的有限性与范围。任意 NaN/Inf 输入均使 `kpu_fabric_create` 返回 `nullptr`，使 `kpu_fabric_advance` 返回 `-1` 并原子保持上一合法微步状态不变。

## L160 几何和衣物确定性

同一个 `l160_determinism` 有三种入口：

- 无参数：原有接触、凸体和不同大小几何断言，标准输出保持不变。
- `--matrix`：额外运行 12 项数值检查，输出原 FNV1A_HASH。分别用 `-O0`、`-O2`、`-O3`、`-O3 -mfma` 在独立 OUT 目录运行 `make -C engine_physics_next l160_check`，始终保留 Makefile 的严格浮点选项。
- `--matrix AVX2_MODULE SCALAR_MODULE`：再用同一连续姿态比对两份不同的本仓原生库。30/60/120/144/240 Hz 的最终状态须逐字节一致，另核对 500 ms 卡顿、50 m 瞬移和非有限姿态的原有边界。Windows 用 DLL，Linux 用 SO；单机两种实现不等于跨设备实测。

```sh
make -C engine_physics_next l160_check OUT=/tmp/l160/check
make -C engine_physics_next ultra OUT=/tmp/l160/avx2 CXXFLAGS="-O3 -std=c++20 -Wall -Wextra -Werror -fPIC -mavx2"
make -C engine_physics_next ultra OUT=/tmp/l160/scalar CXXFLAGS="-O3 -std=c++20 -Wall -Wextra -Werror -fPIC -DZENITH_FORCE_SCALAR"
/tmp/l160/check/l160_determinism --matrix /tmp/l160/avx2/libkritika_physics_next.so /tmp/l160/scalar/libkritika_physics_next.so
```

Windows PowerShell 使用 `mingw32-make`、不同的绝对 OUT 目录以及 `l160_determinism.exe --matrix C:/test/avx2/kritika_physics_next.dll C:/test/scalar/kritika_physics_next.dll`。两个参数不得指向同一个文件；保留两次构建命令和模块摘要，避免把同一编译产物误作不同后端。
