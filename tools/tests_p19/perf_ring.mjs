// 【职责】以独立排序窗口逐样本核对 F9 百分位、滚动和与时间序。
// 【入口】node tools/tests_p19/perf_ring.mjs；直接导入生产监控环形缓冲。
// 【边界】覆盖环绕、重复、负数、非有限值和一个槽，不生成虚构帧率结果。
// 【复核】浏览器绘制另行计时，不能用此 Node 用例代替真实 HUD 性能。
import assert from "node:assert/strict";
import { Ring } from "../../model_viewer_upgrade/p18_sparring/perf_meter.js";
for (const n of [1, 60, 120]) {
  const ring = new Ring(n);
  const window = [];
  for (let i = 0; i < 2048; i++) {
    const value = Math.sin(i % 173) * (i % 8);
    ring.push(value);
    ring.push(NaN);
    window.push(value);
    if (window.length > n) {
      window.shift();
    }
    const sorted = window.slice().sort((a, b) => a - b);
    assert.deepEqual(ring.chronological(), window);
    for (const p of [0, 0.5, 0.95, 0.99, 1]) {
      assert.ok(ring.quantile(p) === sorted[Math.max(0, Math.ceil(p * sorted.length) - 1)]);
    }
    const sum = window.reduce((a, b) => a + b, 0);
    assert.ok(Math.abs(sum - ring.total) < 1e-9);
  }
}
console.log("PASS: 6144 ring updates; chronological order, exact nearest ranks, and sum");
