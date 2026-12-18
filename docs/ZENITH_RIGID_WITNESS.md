# SO(3) 刚体长程见证（GV-27 的原生数值子项）

从审查过的源码构建动态库；不要运行来自交付包的二进制：

```sh
out="$(mktemp -d)"
make -j1 -C engine_physics_next OUT="$out" "$out/libkritika_physics_next.so"
python -B tools/zenith_physics_tests/rigid_witness.py "$out/libkritika_physics_next.so" "$out/witness"
python -B tools/zenith_physics_tests/rotation_check.py "$out/libkritika_physics_next.so" "$out/legacy.json"
```

需 C++20、GNU make、Python 3.11+ 和 `mpmath`（原有高精度测试依赖）。
三次独立进程各用公开 C ABI 对三个非等惯量初态分别积分 50,000 步。
每步用姿态独立重建矩阵，复核 Frobenius 正交误差、行列式、世界角动量、动能漂移、
以及离散 Legendre 方程 `h hat(Π) = F Jd − Jd Fᵀ`。四元数或矩阵正交本身不证明变分演化；
负对照正交但保持不动，必须因不满足离散方程而被拒。
输出各轨每 5,000 步的状态、每步计算的最大误差和文件摘要。
动能漂移如实报告，不宣称此离散法严格保能。
原有 100,000 步、80 位配点真值和随机反步测试保留。

`engine_physics_next/zenith_bridge.cpp` 的 `kpu_rotation_step` 和 native solid 使用同一旋转核，
但 native solid 的游戏段当前走等惯量入口。本见证不证明 Java 房间调用此非等惯量路径，
也不代表已完成整套正式 GV 验收或 Windows 客户端联调。
