// 【模块职责】验证 room.js 内嵌 IR 清洗归一化、二阶 IIR Jury 极点投影、Biquad 熔断与前端画布有限性防线。
// 【上下游】读取同目录 room.js，在 Node vm 沙箱与无 DOM 环境中运行全量回归断言，不修改外部状态。
// 【不变量】断言 0 非有限样本、IR 峰值 <= 0.988553、极点半径 <= 0.999、50,000 行无栈溢出与 48 kHz 既有契约兼容。
// 【修改指南】执行 node --test model_viewer_upgrade/p18_acoustic_room/test_l179_ir_iir_stability.mjs 验证全部用例。
import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import test from "node:test";
import vm from "node:vm";
import { fileURLToPath } from "node:url";

const DIR = path.dirname(fileURLToPath(import.meta.url));
const ROOM_JS_PATH = path.join(DIR, "room.js");
const ROOM_SRC = fs.readFileSync(ROOM_JS_PATH, "utf8");

function loadStabilityApi() {
  const ctx = vm.createContext({ globalThis: {} });
  ctx.globalThis = ctx;
  vm.runInContext(ROOM_SRC, ctx, { filename: "room.js" });
  return ctx.__p18AcousticStability;
}

function createDomSandbox(fetchImpl, initialCase = "open") {
  const canvasOps = [];
  const recordOp = (name, args) => canvasOps.push({ name, args });
  const ctx2d = {
    fillStyle: "", strokeStyle: "", lineWidth: 1,
    fillRect: (...a) => recordOp("fillRect", a),
    beginPath: () => {},
    moveTo: (...a) => recordOp("moveTo", a),
    lineTo: (...a) => recordOp("lineTo", a),
    stroke: () => {},
  };
  const elements = {
    audio: { src: "", currentTime: 0, paused: true, ended: false, pause() {}, load() {}, play: async () => {} },
    plot: { width: 720, height: 166, dataset: {}, getContext: () => ctx2d },
    scene: { value: initialCase, onchange: null },
    play: { disabled: true, onclick: null },
    stop: { onclick: null },
    strength: { value: "0", oninput: null },
    pct: { textContent: "0%" },
    geometry: { textContent: "" },
    status: { textContent: "" },
    device: { textContent: "" },
  };
  const sandbox = {
    console, Math, Number, Array, Object, String, Error, Float32Array, Float64Array,
    document: {
      hidden: false,
      getElementById: (id) => elements[id] || null,
      addEventListener: () => {},
    },
    window: { addEventListener: () => {} },
    navigator: { getGamepads: () => [] },
    fetch: fetchImpl,
    requestAnimationFrame: () => 1,
    cancelAnimationFrame: () => {},
  };
  sandbox.globalThis = sandbox;
  const ctx = vm.createContext(sandbox);
  vm.runInContext(ROOM_SRC, ctx, { filename: "room.js" });
  return { ctx, elements, canvasOps };
}

function countNonFiniteCoords(canvasOps) {
  let bad = 0;
  for (const op of canvasOps) {
    for (const v of op.args) {
      if (typeof v !== "number" || !Number.isFinite(v)) {
        bad += 1;
      }
    }
  }
  return bad;
}

test("1. IR sanitization flushes non-finite and subnormal samples with accurate counts", () => {
  const api = loadStabilityApi();
  const input = [NaN, Infinity, -Infinity, 1e-30, -1e-320, 0, 0.5, -0.25];
  const res = api.sanitizeIrBuffer(input, 48000);
  assert.equal(res.ok, true);
  assert.equal(res.degraded, false);
  assert.equal(res.sampleRate, 48000);
  assert.equal(res.sanitizedNonFiniteCount, 3);
  assert.equal(res.flushedDenormalCount, 2);
  assert.equal(res.samples.length, input.length);
  for (let i = 0; i < 6; i++) {
    assert.equal(res.samples[i], 0);
  }
  for (const s of res.samples) {
    assert.equal(Number.isFinite(s), true);
  }
  assert.ok(res.peak <= api.PEAK_CEILING_LINEAR);
});

test("2. Empty, all-zero, and all-NaN IR buffers degrade deterministically to silence or impulse", () => {
  const api = loadStabilityApi();
  for (const buf of [[], [0, 0, 0], [NaN, Infinity, -Infinity, 1e-320]]) {
    const sil = api.sanitizeIrBuffer(buf, 48000);
    assert.equal(sil.ok, true);
    assert.equal(sil.degraded, true);
    assert.equal(sil.fallback, "silence");
    assert.equal(sil.peak, 0);
    assert.ok(sil.samples.length >= 1);
    assert.ok(Array.from(sil.samples).every((v) => v === 0));

    const imp = api.sanitizeIrBuffer(buf, 48000, { emptyFallback: "impulse" });
    assert.equal(imp.ok, true);
    assert.equal(imp.degraded, true);
    assert.equal(imp.fallback, "impulse");
    assert.ok(imp.samples[0] > 0 && imp.samples[0] <= api.PEAK_CEILING_LINEAR);
    assert.ok(Array.from(imp.samples.slice(1)).every((v) => v === 0));
  }
});

test("3. IR sample rate validation and bounded RMS/peak normalization", () => {
  const api = loadStabilityApi();
  for (const badSr of [0, -48000, NaN, Infinity, -Infinity]) {
    const rej = api.sanitizeIrBuffer([0.5, 0.2], badSr);
    assert.equal(rej.ok, false);
    assert.equal(rej.reason, "invalid_sample_rate");
    assert.equal(rej.sampleRate, null);
    assert.equal(rej.samples.length, 0);
  }
  assert.equal(api.sanitizeIrBuffer([0.5, 0.2], 44100).sampleRate, 44100);
  assert.equal(api.sanitizeIrBuffer([0.5, 0.2], 96000).sampleRate, 96000);
  assert.equal(api.formatSampleRateKHz(48000), "48 kHz");
  assert.equal(api.formatSampleRateKHz(44100), "44.1 kHz");
  assert.equal(api.formatSampleRateKHz(96000), "96 kHz");

  const loud = api.sanitizeIrBuffer(new Float32Array([100.0, -50.0, 25.0]), 48000);
  assert.ok(loud.peak <= api.PEAK_CEILING_LINEAR);
  assert.ok(Array.from(loud.samples).every((v) => Number.isFinite(v) && Math.abs(v) <= api.PEAK_CEILING_LINEAR));

  const tiny = api.sanitizeIrBuffer([1e-9, -1e-9, 1e-9], 48000, { maxGain: 4.0 });
  assert.equal(tiny.gain, 4.0);
  assert.ok(tiny.peak <= api.PEAK_CEILING_LINEAR);
});

test("4. Second-order IIR Jury check, pole projection (r <= 0.999), and 48k impulse convergence", () => {
  const api = loadStabilityApi();
  const cases = [
    { name: "complex_unstable", c: { b0: 1, b1: 0, b2: 0, a1: 0, a2: 1.5 }, proj: true },
    { name: "near_unit_complex", c: { b0: 1, b1: 0, b2: 0, a1: -1.9999, a2: 0.99995 }, proj: true },
    { name: "real_unstable", c: { b0: 1, b1: 0, b2: 0, a1: -2.5, a2: 1.2 }, proj: true },
    { name: "double_pole_unstable", c: { b0: 1, b1: 0, b2: 0, a1: 2.2, a2: 1.21 }, proj: true },
    { name: "non_finite", c: { b0: 1, b1: 0, b2: 0, a1: NaN, a2: 0.5 }, proj: true },
    { name: "already_stable", c: { b0: 0.2, b1: 0.4, b2: 0.2, a1: -1.8, a2: 0.85 }, proj: false },
  ];
  for (const tc of cases) {
    const st = api.stabilizeBiquadCoeffs(tc.c);
    assert.equal(st.stable, true, tc.name);
    assert.equal(st.projected, tc.proj, tc.name);
    assert.ok(Math.abs(st.a2) < 1 - 5e-7, tc.name);
    assert.ok(Math.abs(st.a1) < 1 + st.a2 - 5e-7, tc.name);
    assert.ok(st.maxPoleRadius <= 0.999 + 1e-12, tc.name);
    if (!tc.proj) {
      assert.equal(st.a1, tc.c.a1);
      assert.equal(st.a2, tc.c.a2);
    }
    const bq = new api.GuardedBiquad(tc.c);
    let lastOut = 0;
    for (let i = 0; i < 48000; i++) {
      lastOut = bq.process(i === 0 ? 1.0 : 0.0);
      assert.equal(Number.isFinite(lastOut), true, tc.name);
    }
    assert.ok(Math.abs(lastOut) < 1e-3, `${tc.name} tail=${lastOut}`);
  }
});

test("5. GuardedBiquad flushes denormal state and trips circuit breaker on NaN/Infinity", () => {
  const api = loadStabilityApi();
  const bq = new api.GuardedBiquad({ b0: 0.5, b1: 0.25, b2: 0.1, a1: -0.9, a2: 0.2 });
  assert.equal(bq.process(1e-30), 0);
  assert.equal(bq.h1, 0);
  assert.equal(bq.h2, 0);

  bq.process(1.0);
  for (let i = 0; i < 2000; i++) {
    bq.process(0.0);
  }
  assert.equal(bq.h1, 0);
  assert.equal(bq.h2, 0);

  bq.process(0.5);
  assert.equal(bq.process(NaN), 0);
  assert.equal(bq.h1, 0);
  assert.equal(bq.h2, 0);

  bq.process(0.5);
  assert.equal(bq.process(Infinity), 0);
  assert.equal(bq.h1, 0);
  assert.equal(bq.h2, 0);

  const recovered = bq.process(0.4);
  assert.equal(Number.isFinite(recovered), true);
  assert.ok(Math.abs(recovered - 0.2) < 1e-12);
});

test("6. choose() rejects invalid sr (0/NaN) and formats real 44.1 kHz sample rate", async () => {
  for (const badSr of [0, NaN]) {
    const payload = {
      sr: badSr, input_frames: 48000,
      geometry: { blocked: 0, rays: 8, distance: 3.0, detour: 0, echo_path: 0 },
      haptics: [[0.1, 0.2, 0.3, 0.4, 0.1, 0.1]],
    };
    const { elements, canvasOps } = createDomSandbox(async () => ({ ok: true, json: async () => payload }));
    await new Promise((r) => setTimeout(r, 10));
    assert.equal(elements.play.disabled, true);
    assert.equal(elements.status.textContent.includes("48 kHz"), false);
    assert.equal(countNonFiniteCoords(canvasOps), 0);
  }

  const rec44 = {
    sr: 44100, input_frames: 44100,
    geometry: { blocked: 0, rays: 8, distance: 6.0, detour: 0, echo_path: 0 },
    haptics: [[0.1, 0.2, 0.3, 0.4, 0.1, 0.1], [0.5, 0.1, 0.2, 0.3, 0.1, 0.1]],
  };
  const { elements, canvasOps } = createDomSandbox(async () => ({ ok: true, json: async () => rec44 }));
  await new Promise((r) => setTimeout(r, 10));
  assert.equal(elements.play.disabled, false);
  assert.equal(elements.status.textContent, "44.1 kHz 立体声 · 2 个频谱时刻 · 本机自制音源");
  assert.equal(countNonFiniteCoords(canvasOps), 0);
});

test("7. choose()/draw() clamp zero/non-finite geometry and handle NaN, subnormal, and 50k rows", async () => {
  const bigHaptics = new Array(50000);
  for (let i = 0; i < 50000; i++) {
    bigHaptics[i] = [i / 50000, 0.1, 0.2, 0.15, 0.05, 0.05];
  }
  bigHaptics[0] = [0, NaN, 1e-320, Infinity, NaN, 0];
  const payload = {
    sr: 48000, input_frames: 48000,
    geometry: { blocked: 0, rays: 8, distance: 0, detour: Infinity, echo_path: NaN },
    haptics: bigHaptics,
  };
  const { elements, canvasOps } = createDomSandbox(async () => ({ ok: true, json: async () => payload }));
  await new Promise((r) => setTimeout(r, 20));
  assert.equal(elements.play.disabled, false);
  assert.equal(elements.geometry.textContent.includes("0.00 米"), false);
  assert.equal(elements.geometry.textContent.includes("Infinity"), false);
  assert.equal(elements.geometry.textContent.includes("NaN"), false);
  assert.ok(elements.geometry.textContent.includes("直达 0.25 米"));
  assert.ok(elements.geometry.textContent.includes("绕行 无"));
  assert.ok(elements.geometry.textContent.includes("早反射 无"));
  assert.equal(countNonFiniteCoords(canvasOps), 0);
  assert.ok(canvasOps.length > 50000);
});

test("8. Normal 48 kHz open/stone/clear scenes preserve browser-proof DOM contract and static hygiene", async () => {
  const scenes = {
    open: { sr: 48000, input_frames: 67200, geometry: { blocked: 0, rays: 8, distance: 6.0, detour: 0, echo_path: 0 }, haptics: [[0.1, 0.2, 0.1, 0.1, 0.1, 0.1]] },
    stone: { sr: 48000, input_frames: 67200, geometry: { blocked: 8, rays: 8, distance: 6.0, detour: 7.21, echo_path: 0 }, haptics: [[0.1, 0.1, 0.05, 0.02, 0.05, 0.02], [0.2, 0.12, 0.06, 0.03, 0.06, 0.03]] },
    clear: { sr: 48000, input_frames: 67200, geometry: { blocked: 0, rays: 8, distance: 6.0, detour: 0, echo_path: 0 }, haptics: [[0.1, 0.2, 0.1, 0.1, 0.1, 0.1]] },
  };
  const { elements } = createDomSandbox(async (url) => {
    const key = url.replace(".json", "");
    return { ok: true, json: async () => scenes[key] };
  }, "open");
  await new Promise((r) => setTimeout(r, 10));
  assert.equal(elements.plot.dataset.case, "open");
  assert.equal(elements.status.textContent, "48 kHz 立体声 · 1 个频谱时刻 · 本机自制音源");
  assert.ok(elements.geometry.textContent.includes("0/8"));

  elements.scene.value = "stone";
  await elements.scene.onchange();
  assert.equal(elements.plot.dataset.case, "stone");
  assert.equal(elements.plot.dataset.hapticFrames, "2");
  assert.ok(elements.geometry.textContent.includes("8/8"));
  assert.ok(elements.geometry.textContent.includes("绕行 7.21 米"));

  elements.scene.value = "clear";
  await elements.scene.onchange();
  assert.equal(elements.plot.dataset.case, "clear");
  assert.ok(elements.geometry.textContent.includes("0/8"));
  assert.equal(elements.pct.textContent, "0%");

  assert.equal(ROOM_SRC.includes('"48 kHz'), false);
  assert.equal(ROOM_SRC.includes("Math.max(0.009, ..."), false);
});
