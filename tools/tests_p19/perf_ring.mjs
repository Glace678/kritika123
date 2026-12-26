// 【职责】以独立排序窗口逐样本核对 F9 百分位、滚动和与时间序。
// 【入口】node tools/tests_p19/perf_ring.mjs；直接导入生产监控环形缓冲。
// 【边界】覆盖环绕、重复、负数、非有限值和一个槽，不生成虚构帧率结果。
// 【复核】浏览器绘制另行计时，不能用此 Node 用例代替真实 HUD 性能。
import assert from "node:assert/strict";
import { Meter, Ring } from "../../model_viewer_upgrade/p18_sparring/perf_meter.js";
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

// A frozen export keeps its old observations. A fresh report must not inherit them.
function observeAt(meter, at, tag) {
  meter.frame(at);
  meter.frame(at + 7);
  meter.guardApplied(true, at, at + 2);
  meter.draw(at + 8, tag, { player_guard: true, perf_owner: { tag } }, at + 3);
  meter.net.accept(at, at + 1, at + 1, at + tag);
  meter.hud.push(tag, at + 8);
}
function recent(report) {
  return [
    report.frame_intervals_collected, report.net.probe_samples, report.accepted_guard_transition_samples,
    report.matched_guard_canvas_samples, report.hud_update_durations_ms, report.cpu_draw_p50_ms,
    report.authoritative_owner, report.observed_seconds.length
  ];
}
const meter = new Meter();
observeAt(meter, 100, 2);
const frozen = meter.snapshot(120);
const prior = JSON.stringify(frozen);
meter.pause();
observeAt(meter, 30_100, 4);
const before = meter.snapshot(60_101);
assert.equal(before.accepted_guard_transition_samples, 2);
const partial = meter.snapshot(60_108);
assert.deepEqual(recent(partial), [1, 1, 1, 1, [4], 4, { tag: 4 }, 1]);
meter.pause();
const expired = meter.snapshot(90_108);
assert.deepEqual(recent(expired), [0, 0, 0, 0, [], null, null, 0]);
assert.deepEqual([expired.net.median_rtt_ms, expired.net.clock_rate_estimate_ppm], [null, null]);
assert.equal(expired.dojo_draws, 2, "the separately labelled lifetime count is not a time sample");
assert.equal(JSON.stringify(frozen), prior);
observeAt(meter, 90_200, 6);
assert.deepEqual(recent(meter.snapshot(90_210)), [1, 1, 1, 1, [6], 6, { tag: 6 }, 1]);
console.log("PASS: exact wall-time expiry, short gap, old freeze, fresh samples and lifetime counters");

// After a long pause the next two timely replies must not inherit obsolete clock jitter.
const resumed = new Meter(), net = resumed.net;
net.accept(0, 1, 1, 6);
net.accept(5, 401, 401, 20);
net.accept(61_000, 61_001, 61_001, 61_003);
net.accept(61_010, 61_011, 61_011, 61_013);
assert.equal(resumed.snapshot(61_013).net.probe_samples, 2);
assert.equal(net.data().interarrival_jitter_ms, 0);
