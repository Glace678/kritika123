# 数值复核：一份原始测量，不把接口精度挪给游戏房间

在双精度接触接口、旋转、浅水结果已生成之后，`tools/zenith_physics_tests/verify.py` 从同一轮的
`contact.json`、`rotation.json` 和 `water.json` 读取证据，校验摘要，再生成
`operator_contracts.json`。总收据记录这份派生表的 SHA-256。数值通过不能覆盖原有的速度、
编译、场景和全量验证失败。

```sh
python3 -B tools/zenith_physics_tests/verify.py --water-originals "$INPUTS" --output "$FRESH"
python3 -B tools/zenith_physics_tests/check_operator_receipts.py "$FRESH"
```

第一条非零时保留原退出码和文件。第二条只核对已有证据与拒绝行为，不能将整体验收改写为零。

- EO-01：从 360 个方向的停止距离复算相对各向异性和按同一离散时刻求出的梯形积分；
  另外核对 10,000 个接触样本的粘着、分离与滑动总数、锥投影最差残差、方盒反例。
  同批双精度接口报告相对误差约 5.62e-15，实际房间浮点路径约 1.02e-5，未满足 1e-12。
  因而 `numeric_bridge_limits` 可以为真，而 `including_room_float` 必须仍为假。
- EO-02：用双叉积复算 20 个四元数检查点的世界角动量，检查十万步的累计漂移和单调性。
  从三档步长轨迹相对于 80 位八阶参考解的误差复算阶数。不把抽样点冒充逐步独立复算。
- EO-03：两个各一万步的干湿湖面，逐块检查峰值、最小水深、总质量漂移、错误床面和运动水体对照。
  这不证明帧预算、全域逐格重解或显卡帧率。

反例检查只改内存副本。只要有样本缺失、数值非有限、摘要不符、累计峰值反向，或严格不等号被取等，
不得据此给出完整通过结论。这里仅覆盖三项数值核对，`formal_acceptance` 仍为假。
