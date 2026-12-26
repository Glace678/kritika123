// 【职责】复核完整采样图的每个坐标，以及可见热数据与冻结报告的一致性。
// 【上下游】以假绘图笔记录生产 FrameGraph；不更改浏览器刷新频率或阈值。
// 【不变量】重复画面可复用，发生任何坐标变化都重画，水平段不增删像素。
// 【复核】node tools/tests_p20/perf_display.mjs；真实 F9 另测。
import assert from "node:assert/strict";
import { createServer } from "node:http";
import { Meter, Probes, Ring } from "../../model_viewer_upgrade/p18_sparring/perf_meter.js";
import { FrameGraph, performanceHud } from "../../model_viewer_upgrade/p18_sparring/perf_hud.js";

import { registerHooks } from "node:module";

// The workshop serves this real first-party module under an absolute browser URL.
const prefsFile = new URL("../../model_viewer_upgrade/p18_accessible_room/prefs.js", import.meta.url).href;
const webRoutes = registerHooks({
  resolve(specifier, context, next) {
    return next(specifier === "/zenith/accessibility/prefs.js" ? prefsFile : specifier, context);
  }
});
const previousWindow = globalThis.window, previousStorage = globalThis.localStorage;
globalThis.window ??= new EventTarget();
globalThis.localStorage ??= { getItem: () => null };
let Cues;
try {
  ({ Cues } = await import("../../model_viewer_upgrade/p18_sparring/paint.js"));
} finally {
  webRoutes.deregister();
  if (previousWindow === undefined) {
    delete globalThis.window;
  }
  if (previousStorage === undefined) {
    delete globalThis.localStorage;
  }
}

const nativeFetch = globalThis.fetch;

function checkClockRollover() {
  const probes = new Probes();
  const sample = (start, offset) =>
    assert.equal(probes.accept(start, start + 5 + offset, start + 5 + offset, start + 10), true);
  sample(0, 0);
  sample(10000, 1);
  assert.equal(probes.data().clock_rate_estimate_ppm, 100);
  sample(59999, 4);
  assert.notEqual(probes.data().clock_rate_estimate_ppm, null);
  sample(60000, 10);
  assert.equal(probes.data().clock_offset_change_ms, 0);
  assert.equal(probes.data().clock_rate_estimate_ppm, null);
  sample(64999, 11);
  assert.equal(probes.data().clock_rate_estimate_ppm, null);
  sample(65000, 11);
  assert.equal(probes.data().clock_rate_estimate_ppm, 200);
  assert.equal(probes.data().median_rtt_ms, 10);
}
checkClockRollover();

const pen = {
  canvas: new EventTarget(), draws: 0, points: [],
  beginPath() {},
  clearRect() { this.points = []; },
  moveTo(x, y) { this.points.push([x, y]); },
  lineTo(x, y) { this.points.push([x, y]); },
  stroke() { this.draws++; }
};
const meter = new Meter(), graph = new FrameGraph(pen), ring = new Ring(120);
const view = { net: {} };

function checkTrace(points, values) {
  let p = 0;
  for (let x = 0; x < values.length; ++x) {
    while (p + 1 < points.length && points[p + 1][0] <= x) {
      p++;
    }
    const [a, ya] = points[p], [b, yb] = points[p + 1] ?? points[p];
    const y = b === a ? ya : ya + (yb - ya) * (x - a) / (b - a);
    assert.equal(y, 19 - Math.min(18, values[x] / 3));
  }
}

for (let i = 0; i < 452; i++) {
  const delta = i < 150 ? 18 : 13 + ((i % 17) * (i % 3));
  ring.push(delta);
  meter.raf.push(delta);
  meter.draws.push(delta / 9);
  meter.hud.push(delta / 100);
  graph.draw(ring);
  const drawn = pen.draws;
  graph.draw(ring);
  assert.equal(pen.draws, drawn);
  checkTrace(pen.points, ring.chronological());
  meter.net.accept(i * 17, i * 17 + 2, i * 17 + 3, i * 17 + 9);
  meter.display(view, 3);
  const report = meter.current();
  for (const key of Object.keys(view).filter(k => k !== "net")) {
    assert.deepEqual(report[key], view[key]);
  }
  for (const key of Object.keys(view.net)) {
    assert.deepEqual(report.net[key], view.net[key]);
  }
}
console.log("frame graph: all x/y coordinates, scrolling/steady traces, and report-to-display equality pass");

function checkFrameClockEpochs() {
  const observed = new Meter();
  for (const t of [10, 26, 1276, 1292]) {
    observed.frame(t);
  }
  assert.deepEqual(observed.raf.chronological(), [16, 1250, 16]);
  assert.equal(observed.current().raf_1pct_low_fps, 1000 / 1250);
  const second = observed.minute.export(1292).at(-1);
  assert.equal(second.mean_raf_interval_ms, 633);
  observed.pause();
  observed.frame(90_000);
  observed.frame(90_020);
  assert.deepEqual(observed.raf.chronological(), [16, 1250, 16, 20],
    "a hidden interval must not be treated as a visible stall");
}

function checkRestore() {
  const drawn = pen.draws, points = [...pen.points];
  pen.points = [];
  pen.strokeStyle = "#000000";
  pen.canvas.dispatchEvent(new Event("contextrestored"));
  graph.draw(ring);
  assert.equal(pen.draws, drawn + 1);
  assert.equal(pen.strokeStyle, "#80d9bd");
  assert.deepEqual(pen.points, points);
  graph.draw(ring);
  assert.equal(pen.draws, drawn + 1, "steady restored data is not drawn twice");
}
checkFrameClockEpochs();
checkRestore();
console.log("visible stalls, hidden epochs and restored frame-graph pixels are accounted for");

function visibleHudFixture() {
  const nodes = new Map();
  const element = () => ({
    textContent: "", dataset: {}, replaceChildren() {}, setAttribute() {},
    getContext() { return null; }
  });
  globalThis.document = {
    hidden: false,
    getElementById(id) {
      if (!nodes.has(id)) {
        nodes.set(id, element());
      }
      return nodes.get(id);
    },
    createTextNode: text => ({ data: text }),
    addEventListener() {}
  };
  globalThis.requestAnimationFrame = () => 1;
  globalThis.cancelAnimationFrame = () => {};
  return performanceHud({}, () => {});
}

function checkVisibleGuardEpochs(pane) {
  pane.set(1);
  pane.m.frame(10);
  pane.set(2);
  pane.m.frame(26);
  assert.deepEqual(pane.m.raf.chronological(), [16], "changing detail is continuously visible");
  pane.set(0);
  pane.m = new Meter();
  const opened = performance.now();
  pane.set(1);
  pane.lastProbe = opened;
  assert.equal(pane.m.hud.length, 1, "opening paints the HUD immediately");
  pane.observe(opened + 16);
  assert.equal(pane.m.hud.length, 1, "the first visible frame must not repaint the same HUD");
  pane.observe(pane.lastPaint + 226);
  assert.equal(pane.m.hud.length, 2, "the next ordinary refresh still paints");
  const observe = () => pane.guardObservation();
  pane.guard(true, 10, 15, observe());
  pane.set(0);
  pane.set(1);
  pane.m.draw(12_010, 1, { player_guard: true });
  const afterPause = pane.m.current().guard_ack_state_to_canvas_submit_p50_ms;
  document.hidden = true;
  const hiddenInput = observe();
  pane.guard(false, 12_011, 12_012, hiddenInput);
  document.hidden = false;
  pane.m.draw(14_011, 1, { player_guard: false });
  const afterHidden = pane.m.input.length;
  pane.guard(false, 12_015, 14_015, hiddenInput);
  pane.m.draw(14_016, 1, { player_guard: false });
  const beforeOff = observe();
  pane.set(0);
  pane.set(1);
  pane.guard(true, 14_017, 14_018, beforeOff);
  pane.m.draw(14_019, 1, { player_guard: true });
  assert.deepEqual(pane.m.input.chronological(), [],
    "a reply received after resuming cannot measure a previously unobserved guard");
  const liveEpoch = observe();
  pane.set(2);
  pane.guard(true, 14_020, 14_022, liveEpoch);
  pane.m.draw(14_025, 1, { player_guard: true });
  return { afterPause, afterHidden };
}

async function checkVisibilityAndReport() {
  const pane = visibleHudFixture();
  const { afterPause, afterHidden } = checkVisibleGuardEpochs(pane);
  let requests = 0;
  globalThis.fetch = async () => {
    requests++;
    return { ok: true, json: async () => ({ samples: 1 }) };
  };
  await Promise.all([pane.report(), pane.report()]);
  assert.deepEqual(
    [afterPause, afterHidden, pane.m.input.chronological(), requests],
    [null, 0, [5], 1],
    "do not time hidden intervals or fetch the same in-flight report twice"
  );
  await pane.report();
  assert.equal(requests, 2, "the next completed report can be refreshed normally");
  globalThis.fetch = async () => ({ok: false});
  await pane.report();
  assert.equal(pane.frozen.authoritative_owner, null,
    "a failed fresh report cannot present the last owner's sample as current");
  const notice = document.getElementById("perf-notice");
  assert.match(notice.textContent, /未响应/);
  const frozen = pane.frozen;
  pane.newLesson();
  assert.equal(notice.textContent, "", "a new lesson cannot inherit a completed network failure");
  assert.equal(pane.frozen, frozen, "explicit frozen exports remain usable");
  await pane.report();
  assert.match(notice.textContent, /未响应/);
  globalThis.fetch = async () => ({ok: true, json: async () => ({samples: 2})});
  await pane.report();
  assert.equal(notice.textContent, "", "successful refresh must retire its previous error");
  notice.textContent = "operator notice";
  await pane.report();
  assert.equal(notice.textContent, "operator notice", "unrelated status remains visible");
}
await checkVisibilityAndReport();
// Same-lesson refreshes coalesce, but a snapshot from an old lesson cannot satisfy a new request.
async function checkReportLessonOwnership() {
  const pane = performanceHud({}, () => {});
  const replies = [];
  const originalFetch = globalThis.fetch;
  globalThis.fetch = () => new Promise(resolve => replies.push(resolve));
  const ok = value => ({ ok: true, json: async () => ({ lesson: value }) });
  try {
    pane.m.raf.push(18);
    pane.m.hud.push(0.25);
    pane.m.net.accept(0, 2, 4, 10);
    pane.m.guardApplied(true, 10, 18);
    pane.m.draw(26, 1, { player_guard: true }, 20);
    const first = pane.report();
    assert.equal(first, pane.report());
    pane.newLesson();
    const second = pane.report();
    assert.equal(replies.length, 2, "a new lesson can request its own report immediately");
    replies[0]({ ok: false });
    await first;
    assert.equal(second, pane.report(), "a late previous failure cannot clear an active report");
    assert.equal(pane.frozen, null, "a stale failure cannot publish a report");
    replies[1](ok(2));
    await second;
    const prior = pane.frozen;
    assert.equal(prior.accepted_guard_transition_samples, 0, "old room guard acknowledgements escaped");
    assert.equal(prior.matched_guard_canvas_samples, 0, "old room canvas samples escaped");
    assert.equal(prior.guard_command_ack_p50_ms, null);
    assert.equal(prior.guard_ack_state_to_canvas_submit_p50_ms, null);
    assert.equal(prior.frame_intervals_collected, 1, "continuous browser frames stay sampled");
    assert.deepEqual(prior.hud_update_durations_ms, [0.25], "HUD cost was not reset to improve performance");
    assert.equal(prior.net.probe_samples, 1, "continuous HTTP observation stays intact");
    pane.m.guardApplied(false, 30, 39);
    pane.m.draw(56, 2, { player_guard: false }, 42);
    assert.equal(pane.m.current().guard_command_ack_p50_ms, 9);
    assert.equal(pane.m.current().guard_ack_state_to_canvas_submit_p50_ms, 26);
    const late = pane.report();
    pane.newLesson();
    assert.equal(pane.frozen, prior, "the last explicitly frozen export remains available");
    const current = pane.report();
    replies[3](ok(3));
    await current;
    replies[2](ok(2));
    await late;
    assert.deepEqual(pane.frozen.authoritative_owner, { lesson: 3 });
    assert.deepEqual(pane.m.owner, { lesson: 3 });
  } finally {
    globalThis.fetch = originalFetch;
  }
}
await checkReportLessonOwnership();

console.log("paused/hidden guard, next visible guard, single in-flight report and fresh report pass");

function checkRecentProbeAttempts() {
  const meter = new Meter();
  const recent = [];
  const view = {net: {}};
  for (let index = 0; index < 310; index++) {
    const delay = index === 202 ? 9 : 1 + index % 59;
    const ok = index < 61 || index >= 202 && index % 7 !== 0;
    if (ok) {
      const at = index * 360;
      assert(meter.net.accept(at, at + 1, at + 1, at + delay));
    } else {
      meter.net.fail();
    }
    recent.push(ok ? delay : null);
    if (recent.length > 60) {
      recent.shift();
    }
    const current = recent.filter(value => value !== null).sort((a, b) => a - b);
    // The shipped report uses nearest rank; preserve that convention for even sample counts.
    const median = current.length ? current[Math.ceil(current.length / 2) - 1] : null;
    meter.display(view, 3);
    const report = meter.net.data();
    assert.equal(report.median_rtt_ms, median);
    assert.equal(view.net.median_rtt_ms, median);
    assert.equal(report.http_failure_fraction, (recent.length - current.length) / recent.length);
    if (!current.length) {
      assert.equal(report.interarrival_jitter_ms, null);
      assert.equal(report.clock_rate_estimate_ppm, null);
      assert.equal(report.clock_offset_change_ms, null);
    }
  }
}
checkRecentProbeAttempts();
console.log("last 60 real attempts own the displayed RTT sample set; complete outage and recovery pass");

function checkUnmeasurableAttemptWindow() {
  const {net} = new Meter(), attempts = [];
  for (let index = 0; index < 167; index++) {
    const outcome = index < 5 || index > 128 ? index % 3 : 1;
    const at = index * 1000, duration = 3 + index % 11;
    if (outcome === 2) {
      assert(net.accept(at, at + 1, at + 1, at + duration));
    } else {
      if (outcome === 1) {
        assert.equal(net.accept(at, at + 1, at + 101, at + duration), false);
      }
      net.recordAttempt(outcome === 1);
    }
    attempts.push({outcome, duration});
    if (attempts.length > 60) {
      attempts.shift();
    }
    const delays = attempts.filter(q => q.outcome === 2).map(q => q.duration).sort((a, b) => a - b);
    const report = net.data();
    assert.equal(report.probe_samples, attempts.length);
    assert.equal(report.http_failure_fraction, attempts.filter(q => q.outcome === 0).length / attempts.length);
    assert.equal(report.unmeasurable_http_replies, attempts.filter(q => q.outcome === 1).length);
    assert.equal(report.median_rtt_ms, delays.length ? delays[Math.ceil(delays.length / 2) - 1] : null);
  }
  assert(net.accept(0, 1, 3, 2), "an exactly zero measurable delay is valid");
  assert.equal(net.accept(-Number.MAX_VALUE, 1, 1, Number.MAX_VALUE), false);
}

function replyToProbe(request, response) {
  const sequence = Number(request.url.split("/").pop()), now = performance.now();
  response.setHeader("Connection", "close");
  if (sequence === 3) {
    response.writeHead(503);
  }
  const record = {sequence, received_ms: now, sending_ms: now};
  if (sequence === 1) {
    record.sending_ms += 60_000;
  }
  if (sequence === 4) {
    record.sequence = 0;
  }
  response.end(sequence === 2 ? "not-json" : JSON.stringify(record));
}

async function checkActualLoopbackReplies() {
  const server = createServer(replyToProbe);
  await new Promise((ready, reject) => server.once("error", reject).listen(0, "127.0.0.1", ready));
  const base = "http://127.0.0.1:" + server.address().port + "/";
  const pane = performanceHud({}, () => {});
  pane.set(1);
  globalThis.fetch = (path, options) => nativeFetch(new URL(path, base), options);
  try {
    for (let i = 0; i < 4; i++) {
      await pane.probe();
    }
    const before = pane.m.net.data();
    assert.equal(before.median_rtt_ms, null, "an HTTP 200 with impossible server timing is not zero latency");
    assert.equal(before.http_failure_fraction, 1 / 4);
    assert.equal(before.unmeasurable_http_replies, 3);
    await pane.probe();
    const recovered = pane.m.net.data();
    assert.equal(recovered.probe_samples, 5);
    assert.equal(recovered.http_failure_fraction, 1 / 5);
    assert.equal(recovered.unmeasurable_http_replies, 3);
    assert(recovered.median_rtt_ms >= 0);
    assert.equal(recovered.wire_packet_loss, null);
  } finally {
    globalThis.fetch = nativeFetch;
    pane.set(0);
    await new Promise(done => server.close(done));
  }
}

async function checkProbeAcrossVisibility() {
  const pending = [];
  globalThis.fetch = (url, options) =>
    new Promise(resolve => pending.push({url, signal: options.signal, resolve}));
  const pane = performanceHud({}, () => {});
  const finish = (entry) => {
    const sequence = Number(entry.url.split("/").pop());
    entry.resolve({ok: true, json: async () => ({sequence, received_ms: 0, sending_ms: 0})});
  };
  try {
    pane.set(1);
    const stale = pane.probe();
    pane.set(0);
    pane.set(1);
    const active = pane.probe();
    assert.equal(pending.length, 2, "reopened HUD must not wait for a stale request");
    assert.equal(pending[0].signal.aborted, true);
    finish(pending[0]);
    await stale;
    await pane.probe();
    assert.equal(pending.length, 2, "an old callback cannot release a newer request");
    pane.set(2);
    assert.equal(pending[1].signal.aborted, false, "continuous visibility preserves the sample");
    finish(pending[1]);
    await active;
    assert.equal(pane.m.net.data().probe_samples, 1, "only the live response is counted");
  } finally {
    pane.set(0);
    for (const entry of pending) {
      finish(entry);
    }
    globalThis.fetch = nativeFetch;
  }
}

await checkProbeAcrossVisibility();
await checkActualLoopbackReplies();
checkUnmeasurableAttemptWindow();
console.log("actual owned loopback HTTP replies, bad clock vs HTTP failure," +
  " 60-attempt eviction and recovery pass");

{
  const metrics = new Meter();
  const stillGuarding = { player_guard: true };
  metrics.guardApplied(true, 10, 18);
  metrics.draw(21, 1, stillGuarding, 14);
  assert.equal(metrics.current().guard_ack_state_to_canvas_submit_p50_ms, null);
  assert.equal(metrics.current().accepted_guard_transition_samples, 1);
  metrics.draw(27, 1, stillGuarding, 19);
  assert.equal(metrics.current().guard_ack_state_to_canvas_submit_p50_ms, 17);
  assert.equal(metrics.current().matched_guard_canvas_samples, 1);
  metrics.guardApplied(false, 40, 43);
  metrics.draw(45, 1, {}, 44);
  assert.equal(metrics.current().matched_guard_canvas_samples, 1, "missing state cannot prove guard released");
  metrics.draw(48, 1, { player_guard: false }, 44);
  assert.equal(metrics.current().matched_guard_canvas_samples, 2);
}

async function checkSoundChoice() {
  const cues = new Cues(), pending = [];
  cues.enable = () => new Promise((resolve, reject) => pending.push({ resolve, reject }));
  const first = cues.toggle();
  assert.equal(await cues.toggle(), false);
  assert.equal(pending.length, 1, "two clicks cancel one device request");
  pending[0].resolve(true);
  assert.equal(await first, null);
  const stale = cues.toggle();
  assert.equal(await cues.toggle(), false);
  const current = cues.toggle();
  pending[2].resolve(true);
  assert.equal(await current, true);
  pending[1].reject(new Error("obsolete device"));
  assert.equal(await stale, null);
  assert.equal(await cues.toggle(), false);
  const absent = cues.toggle();
  pending[3].resolve(false);
  assert.equal(await absent, false);
  const activeFailure = cues.toggle();
  pending[4].reject(new Error("current device"));
  await assert.rejects(activeFailure, /current device/);
  const retry = cues.toggle();
  pending[5].resolve(true);
  assert.equal(await retry, true);
}
await checkSoundChoice();
console.log("latest sound choice survives reordered device success and failure; genuine failure can retry");
