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

// An emptied window must not carry floating-point residue into its next observation.
const drained = new Ring(4);
drained.push(0.1);
drained.push(0.2);
drained.dropOldest();
drained.dropOldest();
assert.equal(drained.length, 0);
assert.equal(drained.total, 0, "an empty ring cannot retain an old fractional sum");
drained.push(1e-18);
assert.equal(drained.total, 1e-18);
assert.equal(drained.quantile(0.5), 1e-18);
console.log("PASS: emptied fractional ring starts its next observation exactly");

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

// A busy window can replace its clock reference through failures or successes without a 60s pause.
function checkEvictedClockAnchor() {
  const recent = new Meter().net;
  const reply = (at, offset) => assert.equal(recent.accept(at, at + 2 + offset, at + 2 + offset, at + 4), true);
  reply(0, 0);
  reply(3_000, 1);
  reply(6_000, 1);
  assert.ok(recent.data().clock_rate_estimate_ppm > 0);
  for (let n = 0; n < 57; n++) {
    recent.recordAttempt(false, false, 6_100 + n);
  }
  assert.equal(recent.data().probe_samples, 60);
  assert.ok(recent.data().clock_rate_estimate_ppm > 0, "the baseline still belongs to this window");
  recent.recordAttempt(false, false, 6_300);
  const lost = recent.data();
  assert.equal(lost.median_rtt_ms, 4);
  assert.equal(lost.clock_offset_change_ms, null);
  assert.equal(lost.clock_rate_estimate_ppm, null);
  // Even with an older reply retained, this new anchor cannot inherit the discarded slope.
  reply(7_000, 40);
  reply(13_000, 42);
  assert.ok(Math.abs(recent.data().clock_rate_estimate_ppm - 2e6 / 6000) < 1e-9);
  for (let n = 1; n <= 59; n++) {
    reply(13_000 + n * 25, 42);
  }
  const rebound = recent.data();
  assert.equal(rebound.probe_samples, 60);
  assert.equal(rebound.http_failure_fraction, 0);
  assert.equal(rebound.clock_rate_estimate_ppm, null, "a new 60-reply window has its own clock reference");
}
checkEvictedClockAnchor();
console.log("PASS: clock offsets and slopes discard evicted request-slot anchors");

// A midpoint used for rate estimation is not the time a received observation leaves its window.
function checkAnchorReceiptExpiry() {
  const net = new Meter().net;
  assert.equal(net.accept(0, 50, 50, 100), true);
  assert.equal(net.accept(6000, 6051, 6051, 6100), true);
  const before = net.data().clock_rate_estimate_ppm;
  assert.equal(before, 1e6 / 6000);
  net.expire(50);
  assert.equal(net.data().probe_samples, 2);
  assert.equal(net.data().clock_rate_estimate_ppm, before);
  net.expire(100);
  assert.equal(net.data().probe_samples, 1);
  assert.equal(net.data().clock_rate_estimate_ppm, null);
}
checkAnchorReceiptExpiry();
console.log("PASS: measured receipt age retains the offset anchor until its sample actually expires");
