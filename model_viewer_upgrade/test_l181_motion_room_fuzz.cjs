"use strict";
/* 【模块职责】步迹对照室 room.js 的 236 组 Fuzz 与并发乱序回归测试套件（L181）。
 * 【上下游】通过 Node vm 沙箱加载 model_viewer_upgrade/p18_motion_room/room.js 并驱动模拟 Canvas/DOM/fetch。
 * 【不变量】每组畸形/非有限/超限用例不得触发 clearRect，单用例耗时 < 50 ms，状态栏禁泄原始 JS 异常。
 * 【修改验证】执行 node model_viewer_upgrade/test_l181_motion_room_fuzz.cjs，退出码 0 即全量通过。
 */
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");
const { performance } = require("node:perf_hooks");

const ROOM_JS_PATH = path.join(__dirname, "p18_motion_room", "room.js");
const ROOM_SOURCE = fs.readFileSync(ROOM_JS_PATH, "utf8");
const MAX_CASE_MS = 50;
const RAW_JS_LEAK_RE =
  /TypeError|SyntaxError|ReferenceError|Cannot read|undefined is not|is not iterable|Failed to fetch/i;

function makeValidFrame(frameId = 12, mode = "walk") {
  const observed = {
    frame: frameId,
    path: [[0.2, 0.05], [0.42, 0.08], [0.65, 0.1]],
    heels: [[0.12, -0.14], [-0.1, 0.13]],
  };
  if (mode !== "walk") {
    return { mode, index: 0, observed, match: null, transition: { state: "bypass" } };
  }
  return {
    mode: "walk",
    index: 0,
    observed,
    match: {
      frame: frameId + 100,
      cost: 0.125,
      pose: {
        frame: frameId + 100,
        path: [[0.19, 0.04], [0.4, 0.07], [0.61, 0.09]],
        heels: [[0.11, -0.13], [-0.09, 0.12]],
      },
    },
    transition: { state: "C2" },
  };
}

function makeMeta() {
  return { train: { rows: 120, rate_hz: 60 }, holdout: { rows: 40, rate_hz: 60 } };
}

function createHarness(initialHandler) {
  let fetchHandler = initialHandler;
  const ops = [];
  const ctx2d = {
    strokeStyle: "",
    lineWidth: 1,
    clearRect(x, y, w, h) { ops.push(["clearRect", x, y, w, h]); },
    setLineDash(dash) { ops.push(["setLineDash", [...dash]]); },
    beginPath() { ops.push(["beginPath"]); },
    moveTo(x, y) { ops.push(["moveTo", x, y]); },
    lineTo(x, y) { ops.push(["lineTo", x, y]); },
    arc(x, y, r, s, e) { ops.push(["arc", x, y, r, s, e]); },
    stroke() { ops.push(["stroke", this.strokeStyle]); },
  };
  const makeControl = (val) => ({
    value: val,
    max: "0",
    listeners: {},
    addEventListener(k, fn) { this.listeners[k] = fn; },
  });
  const elements = {
    plot: { width: 620, height: 340, getContext: () => ctx2d },
    row: makeControl("0"),
    mode: makeControl("walk"),
    status: { textContent: "未绑定数据" },
    scope: { textContent: "" },
  };
  const sandbox = {
    document: { getElementById: (id) => elements[id] || null },
    fetch: (key) => fetchHandler(key),
    console, Math, Number, Array, Object, String, Error, Promise,
  };
  vm.createContext(sandbox);
  vm.runInContext(ROOM_SOURCE, sandbox, { filename: "room.js" });
  return {
    sandbox,
    elements,
    ops,
    setFetch(fn) { fetchHandler = fn; },
    clearOps() { ops.length = 0; },
  };
}

function okResponse(payload) {
  return Promise.resolve({ ok: true, status: 200, json: () => Promise.resolve(payload) });
}

function buildMalformedFrameCases() {
  const base = makeValidFrame(10, "walk");
  const cases = [
    null, undefined, true, false, 0, 42, "frame", [], {},
    { observed: null },
    { observed: [] },
    { observed: { frame: 1 } },
    { observed: { frame: 1, path: null, heels: [] } },
    { observed: { frame: 1, path: [], heels: null } },
    { observed: { frame: 1, path: "bad", heels: [] } },
    { observed: { frame: 1, path: [], heels: {} } },
    { observed: { frame: 1, path: [null], heels: [] } },
    { observed: { frame: 1, path: [[]], heels: [] } },
    { observed: { frame: 1, path: [[0.1]], heels: [] } },
    { observed: { frame: 1, path: [], heels: [[0.1]] } },
    { observed: { frame: 1, path: [], heels: ["xy"] } },
    { ...base, match: false },
    { ...base, match: 0 },
    { ...base, match: "" },
    { ...base, match: [] },
    { ...base, match: {} },
    { ...base, match: { ...base.match, pose: null } },
    { ...base, match: { ...base.match, pose: undefined } },
    { ...base, match: { ...base.match, pose: [] } },
    { ...base, match: { ...base.match, pose: { path: null, heels: [] } } },
    { ...base, match: { ...base.match, pose: { path: [], heels: null } } },
    { ...base, transition: null },
    { ...base, transition: undefined },
    { ...base, transition: [] },
    { ...base, transition: {} },
    { ...base, transition: { state: "" } },
    { ...base, transition: { state: "   " } },
    { ...base, transition: { state: 123 } },
  ];
  return cases.map((payload, i) => ({
    category: "malformed_frame",
    name: `malformed_frame_${i}`,
    payload,
  }));
}

function buildNonFiniteCoordCases() {
  const badValues = [
    NaN, Infinity, -Infinity, "0.5", null, undefined, true, {},
    1e4 + 0.01, -1e4 - 0.01, 1e9, -1e9,
  ];
  const out = [];
  badValues.forEach((v, idx) => {
    const f1 = makeValidFrame(20, "walk");
    f1.observed.path[0] = [v, 0.1];
    out.push({ category: "nonfinite_coords", name: `obs_path_x_${idx}`, payload: f1 });

    const f2 = makeValidFrame(21, "walk");
    f2.observed.heels[1] = [0.1, v];
    out.push({ category: "nonfinite_coords", name: `obs_heel_y_${idx}`, payload: f2 });

    const f3 = makeValidFrame(22, "walk");
    f3.match.pose.path[2] = [0.2, v];
    out.push({ category: "nonfinite_coords", name: `match_path_y_${idx}`, payload: f3 });

    const f4 = makeValidFrame(23, "walk");
    f4.match.pose.heels[0] = [v, -0.1];
    out.push({ category: "nonfinite_coords", name: `match_heel_x_${idx}`, payload: f4 });
  });
  return out;
}

function buildOversizedPayloadCases() {
  const lengths = [257, 258, 300, 512, 1024, 5000, 12000, 22000, 44000];
  const out = [];
  lengths.forEach((len) => {
    const big = Array.from({ length: len }, (_, k) => [k * 0.0001, 0.01]);

    const f1 = makeValidFrame(30, "walk");
    f1.observed.path = big;
    out.push({ category: "oversized_payload", name: `obs_path_${len}`, payload: f1 });

    const f2 = makeValidFrame(31, "walk");
    f2.observed.heels = big;
    out.push({ category: "oversized_payload", name: `obs_heels_${len}`, payload: f2 });

    const f3 = makeValidFrame(32, "walk");
    f3.match.pose.path = big;
    out.push({ category: "oversized_payload", name: `match_path_${len}`, payload: f3 });

    const f4 = makeValidFrame(33, "walk");
    f4.match.pose.heels = big;
    out.push({ category: "oversized_payload", name: `match_heels_${len}`, payload: f4 });
  });
  return out;
}

function buildBadMatchCostCases() {
  const badCosts = [
    NaN, Infinity, -Infinity, -0.0001, -1, -99999, "0.125", "NaN",
    null, undefined, true, false, [], {}, [0.1], { value: 0.1 },
    Symbol("cost"), Number.NEGATIVE_INFINITY,
  ];
  const out = [];
  badCosts.forEach((cost, idx) => {
    const f1 = makeValidFrame(40 + idx, "walk");
    f1.match.cost = cost;
    out.push({ category: "bad_match_cost", name: `cost_a_${idx}`, payload: f1 });

    const f2 = makeValidFrame(140 + idx, "walk");
    f2.match.cost = cost;
    f2.transition = { state: "defer-boundary" };
    out.push({ category: "bad_match_cost", name: `cost_b_${idx}`, payload: f2 });
  });
  return out;
}

function buildBadFrameIdCases() {
  const badIds = [
    -1, -100, 0.5, 1.25, NaN, Infinity, -Infinity,
    Number.MAX_SAFE_INTEGER + 1, -Number.MAX_SAFE_INTEGER - 1,
    "0", "12", null, undefined, true, false, [], {}, -0.0001,
  ];
  const out = [];
  badIds.forEach((fid, idx) => {
    const f1 = makeValidFrame(50, "walk");
    f1.observed.frame = fid;
    out.push({ category: "bad_frame_id", name: `obs_frame_${idx}`, payload: f1 });

    const f2 = makeValidFrame(51, "walk");
    f2.match.frame = fid;
    out.push({ category: "bad_frame_id", name: `match_frame_${idx}`, payload: f2 });
  });
  return out;
}

function buildNormalRegressionCases() {
  const out = [];
  for (let i = 0; i < 15; i += 1) {
    out.push({
      name: `normal_walk_${i}`,
      payload: makeValidFrame(i * 3, "walk"),
      expectedStatus: `观测源帧 ${i * 3}｜候选源帧 ${i * 3 + 100} · 代价 0.125 · C2`,
    });
  }
  for (let i = 0; i < 10; i += 1) {
    out.push({
      name: `normal_combat_${i}`,
      payload: makeValidFrame(i * 5, "combat"),
      expectedStatus: `观测源帧 ${i * 5}｜原片旁路，未查询索引`,
    });
    out.push({
      name: `normal_unknown_${i}`,
      payload: makeValidFrame(i * 7, "unknown"),
      expectedStatus: `观测源帧 ${i * 7}｜原片旁路，未查询索引`,
    });
  }
  const zeroPts = makeValidFrame(0, "walk");
  zeroPts.observed.path = [];
  zeroPts.observed.heels = [];
  zeroPts.match.cost = 0;
  zeroPts.match.pose.path = [];
  zeroPts.match.pose.heels = [];
  zeroPts.transition.state = "defer-incompatible";
  out.push({
    name: "normal_boundary_empty_points_zero_cost",
    payload: zeroPts,
    expectedStatus: "观测源帧 0｜候选源帧 100 · 代价 0.000 · defer-incompatible",
  });

  const maxPts = makeValidFrame(999, "walk");
  maxPts.observed.path = Array.from({ length: 256 }, () => [1e4, -1e4]);
  maxPts.observed.heels = Array.from({ length: 256 }, () => [-1e4, 1e4]);
  maxPts.match.pose.path = Array.from({ length: 256 }, () => [0, 0]);
  maxPts.match.pose.heels = Array.from({ length: 256 }, () => [1, -1]);
  out.push({
    name: "normal_boundary_256_points_1e4_coords",
    payload: maxPts,
    expectedStatus: "观测源帧 999｜候选源帧 1099 · 代价 0.125 · C2",
  });

  for (let i = 0; i < 5; i += 1) {
    const f = makeValidFrame(200 + i, "walk");
    f.match = undefined;
    out.push({
      name: `normal_undefined_match_${i}`,
      payload: f,
      expectedStatus: `观测源帧 ${200 + i}｜原片旁路，未查询索引`,
    });
  }
  return out;
}

async function runFuzzSuite(harness) {
  const fuzzCases = [
    ...buildMalformedFrameCases(),
    ...buildNonFiniteCoordCases(),
    ...buildOversizedPayloadCases(),
    ...buildBadMatchCostCases(),
    ...buildBadFrameIdCases(),
  ];
  assert.ok(fuzzCases.length >= 180, `Expected >= 180 fuzz cases, got ${fuzzCases.length}`);
  let maxMs = 0;
  const counts = {};
  for (const tc of fuzzCases) {
    harness.clearOps();
    harness.setFetch(() => okResponse(tc.payload));
    const t0 = performance.now();
    await harness.sandbox.draw();
    const elapsed = performance.now() - t0;
    if (elapsed > maxMs) {
      maxMs = elapsed;
    }
    assert.ok(elapsed < MAX_CASE_MS, `Case ${tc.name} took ${elapsed.toFixed(2)} ms`);
    assert.equal(harness.ops.length, 0, `Case ${tc.name} unexpectedly drew/cleared canvas`);
    const status = harness.elements.status.textContent;
    assert.ok(status.length > 0 && !RAW_JS_LEAK_RE.test(status), `Bad #status: ${status}`);
    counts[tc.category] = (counts[tc.category] || 0) + 1;
  }
  return { total: fuzzCases.length, maxMs, counts };
}

async function runNormalSuite(harness) {
  const normalCases = buildNormalRegressionCases();
  assert.ok(normalCases.length >= 40, `Expected >= 40 normal cases, got ${normalCases.length}`);
  for (const tc of normalCases) {
    harness.clearOps();
    harness.setFetch(() => okResponse(tc.payload));
    await harness.sandbox.draw();
    const clearCalls = harness.ops.filter((op) => op[0] === "clearRect").length;
    assert.equal(clearCalls, 1, `Normal case ${tc.name} must call clearRect once`);
    const colors = harness.ops.filter((op) => op[0] === "stroke").map((op) => op[1]);
    assert.ok(colors.includes("#476067") && colors.includes("#79e5ce"));
    if (tc.payload.match) {
      assert.ok(colors.includes("#ffc082"), `${tc.name} missing match stroke`);
    }
    assert.equal(harness.elements.status.textContent, tc.expectedStatus);
  }
  return normalCases.length;
}

async function runErrorSanitizationTests(harness) {
  harness.clearOps();
  harness.setFetch(() => Promise.resolve({ ok: false, status: 503 }));
  await harness.sandbox.draw();
  assert.equal(harness.ops.length, 0);
  assert.equal(harness.elements.status.textContent, "无法读取所选步态（HTTP 503）");

  harness.clearOps();
  harness.setFetch(() =>
    Promise.resolve({ ok: true, status: 200, json: () => Promise.reject(new SyntaxError("bad json")) }),
  );
  await harness.sandbox.draw();
  assert.equal(harness.ops.length, 0);
  assert.ok(!RAW_JS_LEAK_RE.test(harness.elements.status.textContent));

  harness.clearOps();
  harness.setFetch(() => Promise.reject(new TypeError("Failed to fetch")));
  await harness.sandbox.draw();
  assert.equal(harness.ops.length, 0);
  assert.ok(!RAW_JS_LEAK_RE.test(harness.elements.status.textContent));
}

async function runConcurrencyTests(harness) {
  let resolveSlowValid;
  let rejectSlowError;
  const fastValid = makeValidFrame(77, "walk");

  harness.setFetch((key) => {
    if (key === "frame/walk/1") {
      return new Promise((resolve) => { resolveSlowValid = resolve; });
    }
    return okResponse(fastValid);
  });
  harness.elements.mode.value = "walk";
  harness.elements.row.value = "1";
  const pSlow = harness.sandbox.draw();
  harness.elements.row.value = "2";
  await harness.sandbox.draw();
  const statusAfterFast = harness.elements.status.textContent;
  assert.equal(statusAfterFast, "观测源帧 77｜候选源帧 177 · 代价 0.125 · C2");

  harness.clearOps();
  resolveSlowValid({ ok: true, status: 200, json: () => Promise.resolve(makeValidFrame(11, "combat")) });
  await pSlow;
  assert.equal(harness.ops.length, 0, "Stale valid response must not redraw canvas");
  assert.equal(harness.elements.status.textContent, statusAfterFast);

  harness.setFetch((key) => {
    if (key === "frame/walk/3") {
      return new Promise((_resolve, reject) => { rejectSlowError = reject; });
    }
    return okResponse(fastValid);
  });
  harness.elements.row.value = "3";
  const pSlowErr = harness.sandbox.draw();
  harness.elements.row.value = "4";
  await harness.sandbox.draw();
  harness.clearOps();
  rejectSlowError(new TypeError("Network timeout"));
  await pSlowErr;
  assert.equal(harness.ops.length, 0, "Stale error must not touch canvas");
  assert.equal(harness.elements.status.textContent, statusAfterFast);
}

async function main() {
  const initialFrame = makeValidFrame(1, "walk");
  const harness = createHarness((key) => okResponse(key === "meta" ? makeMeta() : initialFrame));
  await new Promise((resolve) => setImmediate(resolve));
  assert.equal(harness.elements.status.textContent, "观测源帧 1｜候选源帧 101 · 代价 0.125 · C2");

  const fuzzResult = await runFuzzSuite(harness);
  const normalCount = await runNormalSuite(harness);
  await runErrorSanitizationTests(harness);
  await runConcurrencyTests(harness);

  const totalCases = fuzzResult.total + normalCount;
  assert.ok(totalCases >= 220, `Expected >= 220 total cases, got ${totalCases}`);
  console.log(JSON.stringify({
    status: "PASS",
    total_cases: totalCases,
    fuzz_cases: fuzzResult.total,
    normal_cases: normalCount,
    categories: fuzzResult.counts,
    max_case_ms: Number(fuzzResult.maxMs.toFixed(3)),
  }, null, 2));
}

main().catch((err) => {
  console.error(err);
  process.exit(1);
});
