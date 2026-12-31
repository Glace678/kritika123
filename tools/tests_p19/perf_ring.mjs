// 【职责】以独立排序窗口逐样本核对 F9 百分位、滚动和与时间序。
// 【入口】node tools/tests_p19/perf_ring.mjs；直接导入生产监控环形缓冲。
// 【边界】覆盖环绕、重复、负数、非有限值和一个槽，不生成虚构帧率结果。
// 【复核】浏览器绘制另行计时，不能用此 Node 用例代替真实 HUD 性能。
import assert from "node:assert/strict";
import { Meter, Probes, Ring } from "../../model_viewer_upgrade/p18_sparring/perf_meter.js";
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

// 1. Ring(1) high-frequency overwrite wrap-around, dropOldest, and expire invariants.
function checkRingOneHighFreqWrap() {
  const ring = new Ring(1);
  for (let i = 0; i < 1024; i++) {
    const value = (i % 2 === 0 ? 1 : -1) * ((i * 37) % 101) * 0.25;
    ring.push(value, 1000 + i * 5);
    assert.equal(ring.length, 1);
    assert.equal(ring.next, 0);
    assert.deepEqual(ring.chronological(), [value]);
    assert.deepEqual(ring.sorted(), [value]);
    assert.equal(ring.quantile(0), value);
    assert.equal(ring.quantile(0.5), value);
    assert.equal(ring.quantile(1), value);
    assert.ok(Math.abs(ring.total - value) < 1e-12);
  }
  ring.dropOldest();
  assert.equal(ring.length, 0);
  assert.equal(ring.total, 0);
  assert.equal(ring.quantile(0.5), null);
  ring.push(42, 9000);
  assert.equal(ring.expire(9000), Infinity);
  assert.equal(ring.length, 0);
  assert.equal(ring.total, 0);
}
checkRingOneHighFreqWrap();
console.log("PASS: Ring(1) high-frequency overwrite wrap-around and expiry invariants");

// 2. Ring(4) continuous >1000-write multi-round wrap-around index and sum invariants.
function checkRingFourMultiRoundWrap() {
  const ring = new Ring(4);
  const window = [];
  for (let i = 0; i < 1200; i++) {
    const value = ((i * 19 + 7) % 23) - 11;
    ring.push(value, i * 10);
    window.push(value);
    if (window.length > 4) {
      window.shift();
    }
    const sorted = window.slice().sort((a, b) => a - b);
    assert.equal(ring.length, Math.min(i + 1, 4));
    assert.equal(ring.next, (i + 1) % 4);
    assert.deepEqual(ring.chronological(), window);
    assert.deepEqual(ring.sorted(), sorted);
    const expectedSum = window.reduce((a, b) => a + b, 0);
    assert.ok(Math.abs(ring.total - expectedSum) < 1e-9);
    for (const p of [0, 0.25, 0.5, 0.75, 1]) {
      assert.equal(ring.quantile(p), sorted[Math.max(0, Math.ceil(p * sorted.length) - 1)]);
    }
  }
}
checkRingFourMultiRoundWrap();
console.log("PASS: Ring(4) >1000-write multi-round wrap-around index and quantile invariants");

// 3. Ring(0) explicit NaN degradation contract lock (read-only perf_meter.js boundary).
function checkRingZeroDegenerateContract() {
  const empty = new Ring(0);
  assert.equal(empty.length, 0);
  assert.equal(empty.next, 0);
  assert.equal(empty.total, 0);
  assert.equal(empty.quantile(0.5), null);
  empty.push(NaN, 50);
  assert.equal(empty.next, 0);
  assert.equal(empty.total, 0);
  // Finite push on Ring(0) computes (next + 1) % 0 => NaN and total -= undefined => NaN.
  empty.push(1, 100);
  assert.equal(empty.length, 0);
  assert.ok(Number.isNaN(empty.next), "Ring(0).push currently degrades next to NaN");
  assert.ok(Number.isNaN(empty.total), "Ring(0).push currently degrades total to NaN");
  assert.deepEqual(empty.chronological(), []);
  assert.deepEqual(empty.sorted(), []);
  assert.equal(empty.quantile(0.5), null);
}
checkRingZeroDegenerateContract();
console.log("PASS: Ring(0) NaN degradation boundary contract locked against silent drift");

// 4. -0.0, +Infinity, -Infinity, and NaN sample push state boundary checks.
function checkRingNonFiniteAndNegZero() {
  const ring = new Ring(4);
  ring.push(-0.0, 10);
  assert.equal(ring.length, 1);
  assert.equal(ring.next, 1);
  assert.ok(Object.is(ring.quantile(0.5), -0));
  assert.ok(Number.isFinite(ring.total) && ring.total === 0);
  for (const bad of [NaN, Infinity, -Infinity, undefined]) {
    ring.push(bad, 20);
  }
  assert.equal(ring.length, 1);
  assert.equal(ring.next, 1);
  assert.deepEqual(ring.chronological(), [-0]);
  ring.push(5, 30);
  ring.push(-5, 40);
  ring.push(Infinity, 50);
  ring.push(-Infinity, 60);
  ring.push(0.0, 70);
  assert.equal(ring.length, 4);
  assert.equal(ring.next, 0);
  // lower(0) finds slot before -0 because (-0 < 0) is false; both compare numerically equal.
  assert.deepEqual(ring.sorted(), [-5, 0, -0, 5]);
  assert.ok(Math.abs(ring.total) < 1e-12);
}
checkRingNonFiniteAndNegZero();
console.log("PASS: Ring ignores non-finite samples and handles -0.0 cleanly");

// 5. Empty Ring quantile boundary across valid and out-of-range p values.
function checkQuantileEmptyRing() {
  const ring = new Ring(4);
  const probes = [0, 0.5, 1, -0.1, 1.5, NaN, Infinity, -Infinity];
  for (const p of probes) {
    assert.equal(ring.quantile(p), null);
  }
  ring.push(12, 100);
  ring.push(24, 200);
  assert.equal(ring.expire(200), Infinity);
  for (const p of probes) {
    assert.equal(ring.quantile(p), null);
  }
}
checkQuantileEmptyRing();
console.log("PASS: empty and post-expiry Ring.quantile consistently returns null");

// 6. Ring.quantile p=0 / p=1 endpoints and monotonicity in half-full and full rings.
function checkQuantileEndpointsAndMonotonicity() {
  const half = new Ring(8);
  const full = new Ring(4);
  for (const v of [30, 10, 40, 20]) {
    half.push(v, 100);
    full.push(v + 100, 50);
  }
  for (const v of [30, 10, 40, 20]) {
    full.push(v, 100);
  }
  for (const ring of [half, full]) {
    assert.equal(ring.quantile(0), 10);
    assert.equal(ring.quantile(1), 40);
    const ps = [0, 0.01, 0.25, 0.5, 0.75, 0.99, 1];
    let prev = -Infinity;
    for (const p of ps) {
      const q = ring.quantile(p);
      assert.ok(q >= prev, `quantile(${p}) must be non-decreasing`);
      prev = q;
    }
  }
}
checkQuantileEndpointsAndMonotonicity();
console.log("PASS: Ring.quantile p=0/p=1 endpoints and monotonicity hold for half-full and full rings");

// 7. Ring.quantile out-of-range contract lock (p=-0.1, p=1.5, p=NaN) without state pollution.
function checkQuantileOutOfRangeContract() {
  const half = new Ring(8);
  const full = new Ring(4);
  for (const v of [30, 10, 40, 20]) {
    half.push(v, 100);
    full.push(v, 100);
  }
  // Half-full: order has uninitialized trailing 0s, so p=1.5 reads 0; p=NaN reads undefined.
  assert.equal(half.quantile(-0.1), 10);
  assert.equal(half.quantile(1.5), 0);
  assert.equal(half.quantile(NaN), undefined);
  assert.equal(half.quantile(0.5), 20);
  assert.deepEqual(half.sorted(), [10, 20, 30, 40]);
  // Full: order has length 4, so p=1.5 and p=NaN both read out-of-bounds undefined.
  assert.equal(full.quantile(-0.1), 10);
  assert.equal(full.quantile(1.5), undefined);
  assert.equal(full.quantile(NaN), undefined);
  assert.equal(full.quantile(0.5), 20);
  assert.deepEqual(full.sorted(), [10, 20, 30, 40]);
}
checkQuantileOutOfRangeContract();
console.log("PASS: Ring.quantile out-of-range contract locked for half-full and full rings");

// 8. Minutes expiry under timestamp regression (now < last) and huge multi-window jumps.
function checkMinutesRegressionAndLargeJump() {
  const m = new Meter();
  m.frame(5000);
  m.frame(5016);
  // Regressed frame timestamp (t < last) yields v < 0 and must not add a frame interval.
  m.frame(4000);
  const snapBack = m.snapshot(3000);
  assert.equal(snapBack.frame_intervals_collected, 1);
  assert.deepEqual(snapBack.observed_seconds, []);
  // Jump across 10 minutes (600s) to the exact same modulo-60 bucket (sec 5 -> sec 605).
  const snapJump = m.snapshot(605_000);
  assert.equal(snapJump.frame_intervals_collected, 0);
  assert.deepEqual(snapJump.observed_seconds, []);
  // New frames in sec 605 must cleanly overwrite the stale modulo-60 bucket without inheriting old counts.
  m.pause();
  m.frame(605_000);
  m.frame(605_020);
  const fresh = m.snapshot(605_020);
  assert.equal(fresh.frame_intervals_collected, 1);
  assert.equal(fresh.observed_seconds.length, 1);
  assert.equal(fresh.observed_seconds[0].relative_second, 0);
  assert.equal(fresh.observed_seconds[0].raf_intervals, 1);
  assert.equal(fresh.observed_seconds[0].mean_raf_interval_ms, 20);
}
checkMinutesRegressionAndLargeJump();
console.log("PASS: Minutes handles timestamp regression and multi-window modulo-60 jumps cleanly");

// 9. Probes.accept malformed ordering matrix: t2 < t1, t3 < t0, and negative RTT delay.
function checkProbesMalformedOrderingMatrix() {
  const cases = [
    [100, 120, 110, 150], // t2 < t1
    [100, 105, 106, 99],  // t3 < t0
    [100, 105, 120, 110], // negative RTT: elapsed 10 - server 15 = -5
    [200, 190, 180, 170], // both t2 < t1 and t3 < t0
    [100, 100, 100.5, 100], // zero elapsed with positive server processing => negative RTT
  ];
  const empty = new Probes();
  for (const args of cases) {
    assert.equal(empty.accept(...args), false);
  }
  assert.equal(empty.data().probe_samples, 0);
  assert.equal(empty.data().median_rtt_ms, null);
  const seeded = new Probes();
  assert.equal(seeded.accept(1000, 1002, 1004, 1010), true);
  const before = JSON.stringify(seeded.data());
  const rttBefore = seeded.rtt.chronological();
  for (const args of cases) {
    assert.equal(seeded.accept(...args), false);
  }
  assert.equal(JSON.stringify(seeded.data()), before);
  assert.deepEqual(seeded.rtt.chronological(), rttBefore);
}
checkProbesMalformedOrderingMatrix();
console.log("PASS: Probes.accept rejects inverted timestamps and negative RTT without pollution");

// 10. Probes.accept non-finite timestamp matrix (NaN, ±Infinity, undefined, finite overflow).
function checkProbesNonFiniteTimestampMatrix() {
  const probes = new Probes();
  assert.equal(probes.accept(100, 102, 103, 106), true);
  const before = JSON.stringify(probes.data());
  const lastBefore = probes.lastMeasuredAt;
  const badValues = [NaN, Infinity, -Infinity, undefined];
  for (const bad of badValues) {
    for (let pos = 0; pos < 4; pos++) {
      const args = [200, 202, 203, 206];
      args[pos] = bad;
      assert.equal(probes.accept(...args), false);
    }
  }
  // Finite extreme timestamps whose differences overflow to Infinity must also be rejected.
  assert.equal(probes.accept(-1e308, -1e308, 1e308, 1e308), false);
  assert.equal(probes.accept(-1e308, 0, 0, 1e308), false);
  assert.equal(JSON.stringify(probes.data()), before);
  assert.equal(probes.lastMeasuredAt, lastBefore);
  assert.equal(probes.answers.length, 1);
  assert.equal(probes.rtt.length, 1);
}
checkProbesNonFiniteTimestampMatrix();
console.log("PASS: Probes.accept rejects all non-finite and overflowing timestamps without pollution");
