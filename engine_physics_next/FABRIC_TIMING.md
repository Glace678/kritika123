# 独立衣物求解性能对照

先分别对基线和候选执行 `make ultra OUT=<绝对新目录>`，不要复用产物。使用同一个本仓 `tools/zenith_physics_tests/fabric_timing_witness.cpp`，用各自的 `zenith_bridge.h` 和动态库生成两个证据程序。链接时直接传动态库的绝对路径；换用相同名的另一编译产物不构成复验。

```sh
g++ -std=c++20 -O3 -ffp-contract=off -Iengine_physics_next \
  tools/zenith_physics_tests/fabric_timing_witness.cpp "$BASE_LIB" -o "$WORK/native"
g++ -std=c++20 -O3 -ffp-contract=off -Iengine_physics_next \
  tools/zenith_physics_tests/fabric_timing_witness.cpp "$NEW_LIB" -o "$WORK/candidate"
(cd "$WORK" && python3 /本仓/tools/zenith_physics_tests/fabric_paired_timing.py "$POSES" "$CPU" > summary.json)
```

适用于小端 Linux。POSES 是只读、获准使用的 481 个连续自有 `KpuFabricPose` 记录；按 C 布局依次排列，每条 20 个三轴关节点、三轴风和横滚（double）。CPU 必须是允许范围内、有不同核可用作读出的逻辑核。三组顺序交替，保留每帧未取整耗时和状态哈希，禁止只记最快的一次。文件已存在则失败，保持证据不被覆盖。

使用 `-DZENITH_FORCE_SCALAR` 重新构建候选可验证无 SIMD 退路。独立连续碰撞证据另用当前 `tools/zenith_physics_tests/fabric_oracle.py` 与现有 `fabric_check.py`；不能用较快的时长替代几何和状态校验。
