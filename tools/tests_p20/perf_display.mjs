// 【职责】复核完整采样图的每个坐标，以及可见热数据与冻结报告的一致性。
// 【上下游】以假绘图笔记录生产 FrameGraph；不更改浏览器刷新频率或阈值。
// 【不变量】重复画面可复用，发生任何坐标变化都重画，水平段不增删像素。
// 【复核】node tools/tests_p20/perf_display.mjs；真实 F9 另测。
import assert from "node:assert/strict";
import { Meter, Ring } from "../../model_viewer_upgrade/p18_sparring/perf_meter.js";
import { FrameGraph, performanceHud } from "../../model_viewer_upgrade/p18_sparring/perf_hud.js";

const pen = {
  draws: 0, points: [],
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

async function checkVisibilityAndReport() {
  const nodes = new Map();
  const element = () => ({
    textContent: "", dataset: {}, replaceChildren() {}, setAttribute() {},
    getContext() { return null; }
  });
  globalThis.document = {
    hidden: false,
    getElementById(id) {
      if (!nodes.has(id)) nodes.set(id, element());
      return nodes.get(id);
    },
    createTextNode: text => ({ data: text }),
    addEventListener() {}
  };
  globalThis.requestAnimationFrame = () => 1;
  globalThis.cancelAnimationFrame = () => {};
  const pane = performanceHud({}, () => {});
  pane.set(1);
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
}
await checkVisibilityAndReport();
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
