# GV-35：150° 扭转的工坊几何见证

生产工坊通过 `GET /zenith/pose/<token>/1/dqs` 消费真实的 CPU DQS。测试不启动原版客户端，
不读取游戏资产。作者自制的腕、肩、髋测试体是沿三个坐标轴的变径管。每管 7 个横截面，
每截面 96 顶点，以不同权重分布绑定到两根骨骼；第二根骨骼绕管轴旋转 150°，
两骨再做相同非零平移。按照同一已知静态包围盒恢复 HTTP 返回点的原坐标。

对照不用工坊 DQS 实现：单位四元数共轴混合的角度可从解析复数半角求出；
以三维点在已知截面基上的有向面积与独立正 96 边形面积核对。
未经扭转的参考帧、LBS 面积收缩、非刚性合法变换被 DQS 明确拒绝三重对照均参与。
还拒绝用静止帧、LBS 帧或截断顶点替换实测 DQS；复算不读取先前通过字段。

三进程各 21 截面的最小 DQS 面积保持率为 0.9999999999999988。
50/50 权重 LBS 保持率约 0.0669872981，和 cos²(75°) 一致。
DQS 的最大横截面三维点绝对误差为 7.994e-15 源单位。

这些结果证明局部解析截面，不是变形三角网格整体容积、不同骨轴与权重的所有姿势，
也不能证明原角色、D3D9 顶点着色器接线、熵加权补偿或 Windows 终验。

在客户端仓根目录运行（依赖仓库工坊的 NumPy / SciPy）：

```sh
mkdir -p "$OUT"
export OPENBLAS_NUM_THREADS=1
for i in 1 2 3; do
  PYTHONPATH=.:model_viewer_upgrade python3 -B tools/test_zenith_dqs_sections.py "$OUT/dqs-$i.json" || exit
done
PYTHONPATH=.:model_viewer_upgrade python3 -B tools/test_zenith_dqs_sections.py --recheck \
  "$OUT/dqs-1.json" "$OUT/dqs-2.json" "$OUT/dqs-3.json"
```
