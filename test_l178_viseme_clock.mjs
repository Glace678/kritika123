// 【模块职责】验证 VisemeClock 硬件时钟外推、阻尼校准、前后台切换及 player.js DOM 契约。
// 【上下游】导入 model_viewer_upgrade/p18_viseme_room/player.js；由 `node --test test_l178_viseme_clock.mjs` 运行。
// 【不变量】30 分钟 100 次随机 Seek 与 0.5x–2.0x 倍速下最大与 p95 偏差 ≤ 8 ms，零反跳，零 NaN。
// 【修改指南】仿真采用固定种子 1782026 以保证结果可复现，覆盖 ±50 ppm 晶振漂移与 25 ms 媒体线程步长。
import test from "node:test";
import assert from "node:assert/strict";
import { VisemeClock, bindPlayer, formatRate } from "./model_viewer_upgrade/p18_viseme_room/player.js";

const RATES = [0.5, 0.75, 1.0, 1.25, 1.5, 2.0];
const DURATION_MS = 30 * 60 * 1000;
const FRAME_WALL_MS = 1000 / 60;
const MEDIA_STEP_WALL_MS = 25;
const TIMEUPDATE_WALL_MS = 250;

function mulberry32(seed) {
  let state = seed >>> 0;
  return () => {
    state = (state + 0x6d2b79f5) >>> 0;
    let t = Math.imul(state ^ (state >>> 15), 1 | state);
    t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t;
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
}

function percentile(sorted, p) {
  if (sorted.length === 0) {
    return 0;
  }
  const idx = Math.min(sorted.length - 1, Math.floor(sorted.length * p));
  return sorted[idx];
}

function runDriftAndSeekSimulation(driftPpm, seed) {
  const rng = mulberry32(seed);
  const driftFactor = 1 + driftPpm * 1e-6;
  const totalWallMs = 30 * 60 * 1000;
  const clipDurationMs = 90 * 60 * 1000;
  const seekCount = 100;
  const seekWallTimes = [];
  for (let i = 0; i < seekCount; i++) {
    seekWallTimes.push(Math.floor(rng() * (totalWallMs - 1000)) + 500);
  }
  seekWallTimes.sort((a, b) => a - b);

  let wallMs = 0;
  let hwSec = 0;
  let trueAudioMs = 0;
  let mediaThreadAudioMs = 0;
  let rate = 1.0;
  let nextMediaTickWallMs = MEDIA_STEP_WALL_MS;
  let nextTimeupdateWallMs = TIMEUPDATE_WALL_MS;
  let seekIdx = 0;
  let rateChangeIdx = 0;
  const rateChangeInterval = Math.floor(totalWallMs / (RATES.length * 4));

  const clock = new VisemeClock({ getHwSec: () => hwSec });
  clock.setPlaying(true, 0, rate, hwSec);

  const errors = [];
  const naiveErrors = [];
  let backwardJumps = 0;
  let nanCount = 0;
  let prevSampleMs = 0;

  while (wallMs < totalWallMs) {
    const prevWallMs = wallMs;
    const prevAudioMs = trueAudioMs;
    const nextWallMs = wallMs + FRAME_WALL_MS;
    const dtWallMs = nextWallMs - prevWallMs;
    wallMs = nextWallMs;
    hwSec = (wallMs / 1000) * driftFactor;
    trueAudioMs = Math.min(clipDurationMs, prevAudioMs + dtWallMs * rate);

    let jumped = false;

    while (nextMediaTickWallMs <= wallMs) {
      const tickAudioMs = Math.min(
        clipDurationMs,
        prevAudioMs + (nextMediaTickWallMs - prevWallMs) * rate
      );
      mediaThreadAudioMs = tickAudioMs;
      if (nextTimeupdateWallMs <= nextMediaTickWallMs) {
        const tuHwSec = (nextMediaTickWallMs / 1000) * driftFactor;
        clock.onMediaSample(mediaThreadAudioMs, rate, tuHwSec);
        nextTimeupdateWallMs += TIMEUPDATE_WALL_MS;
      }
      nextMediaTickWallMs += MEDIA_STEP_WALL_MS;
    }

    if (seekIdx < seekWallTimes.length && wallMs >= seekWallTimes[seekIdx]) {
      trueAudioMs = rng() * (DURATION_MS - 5000);
      mediaThreadAudioMs = trueAudioMs;
      clock.anchor(mediaThreadAudioMs, rate, hwSec);
      prevSampleMs = mediaThreadAudioMs;
      jumped = true;
      seekIdx += 1;
    }

    if (wallMs >= (rateChangeIdx + 1) * rateChangeInterval) {
      rate = RATES[rateChangeIdx % RATES.length];
      clock.anchor(trueAudioMs, rate, hwSec);
      prevSampleMs = trueAudioMs;
      jumped = true;
      rateChangeIdx += 1;
    }

    const sampledMs = clock.nowMs(hwSec);
    if (!Number.isFinite(sampledMs) || sampledMs < 0) {
      nanCount += 1;
    }
    if (!jumped && sampledMs + 1e-9 < prevSampleMs) {
      backwardJumps += 1;
    }
    prevSampleMs = sampledMs;
    errors.push(Math.abs(sampledMs - trueAudioMs));
    naiveErrors.push(Math.abs(mediaThreadAudioMs - trueAudioMs));
  }

  errors.sort((a, b) => a - b);
  naiveErrors.sort((a, b) => a - b);
  return {
    maxErrMs: errors[errors.length - 1],
    p95ErrMs: percentile(errors, 0.95),
    naiveMaxErrMs: naiveErrors[naiveErrors.length - 1],
    backwardJumps,
    nanCount,
    sampleCount: errors.length
  };
}

function createFakeElement(id, extras = {}) {
  const listeners = new Map();
  return {
    id,
    disabled: false,
    value: "0",
    textContent: "",
    dataset: {},
    ...extras,
    addEventListener(type, fn) {
      if (!listeners.has(type)) {
        listeners.set(type, []);
      }
      listeners.get(type).push(fn);
    },
    dispatch(type, event = {}) {
      const list = listeners.get(type) || [];
      for (const fn of list) {
        fn(event);
      }
    }
  };
}

function createFakeEnv() {
  const elements = new Map();
  const face = createFakeElement("face");
  const audio = createFakeElement("voice", {
    currentTime: 0,
    duration: 10,
    playbackRate: 1,
    paused: true,
    ended: false,
    src: "",
    load() {},
    play() {
      this.paused = false;
      this.ended = false;
      this.dispatch("play");
      this.dispatch("playing");
      return Promise.resolve();
    },
    pause() {
      this.paused = true;
      this.dispatch("pause");
    }
  });
  const seek = createFakeElement("seek", { value: "0", disabled: true });
  const rate = createFakeElement("rate", {
    value: "1",
    options: RATES.map((r) => ({ value: String(r) }))
  });
  const rateLabel = createFakeElement("rate-label", { textContent: "1.0x" });
  for (const [id, extras] of [
    ["start", { disabled: true }],
    ["pause", { disabled: true }],
    ["continue", { disabled: true }],
    ["mouth", { textContent: "REST" }],
    ["time", { textContent: "0 ms" }],
    ["confidence", { textContent: "待机" }],
    ["status", { textContent: "" }]
  ]) {
    elements.set(id, createFakeElement(id, extras));
  }
  for (const el of [face, audio, seek, rate, rateLabel]) {
    elements.set(el.id, el);
  }

  const docListeners = new Map();
  const doc = {
    hidden: false,
    getElementById: (id) => elements.get(id) || null,
    addEventListener(type, fn) {
      if (!docListeners.has(type)) docListeners.set(type, []);
      docListeners.get(type).push(fn);
    },
    dispatch(type) {
      for (const fn of docListeners.get(type) || []) fn();
    }
  };

  let rafSeq = 0;
  let cancelCount = 0;
  const rafQueue = new Map();
  const clip = {
    key: "test-clip",
    shape_names: ["REST", "M", "F", "TH", "T", "S", "SH", "A", "E", "I", "O", "U"],
    cues: [[0, 7, 15], [250, 8, 14], [500, 9, 13], [750, 10, 12]]
  };

  return {
    doc, face, audio, seek, rate, rateLabel, clip,
    getCancelCount: () => cancelCount,
    runNextRaf() {
      const entries = Array.from(rafQueue.entries());
      rafQueue.clear();
      for (const [, fn] of entries) fn();
    },
    requestAnimationFrame(fn) {
      rafSeq += 1;
      rafQueue.set(rafSeq, fn);
      return rafSeq;
    },
    cancelAnimationFrame(id) {
      cancelCount += 1;
      rafQueue.delete(id);
    }
  };
}

for (const driftPpm of [50, -50]) {
  test(`30-min playback (100 seeks, 0.5x-2.0x, 25ms step, ${driftPpm > 0 ? "+50" : "-50"} ppm drift) <= 8 ms`, () => {
    const res = runDriftAndSeekSimulation(driftPpm, 1782026);
    assert.ok(res.sampleCount > 100000, "should simulate full 30 minutes at 60fps");
    assert.equal(res.nanCount, 0, "must produce zero NaN or negative values");
    assert.equal(res.backwardJumps, 0, "must produce zero backward jumps during continuous playback");
    assert.ok(res.maxErrMs <= 8, `expected max <= 8 ms, got ${res.maxErrMs.toFixed(3)} ms`);
    assert.ok(res.p95ErrMs <= 8, `expected p95 <= 8 ms, got ${res.p95ErrMs.toFixed(3)} ms`);
    assert.ok(res.naiveMaxErrMs > 30, `expected baseline naive error > 30 ms, got ${res.naiveMaxErrMs.toFixed(3)} ms`);
  });
}

test("VisemeClock prefers running AudioContext and falls back seamlessly to performance.now()", () => {
  let perfMs = 50000;
  const fakeAudioCtx = { state: "suspended", currentTime: 0 };
  const clock = new VisemeClock({
    getAudioContext: () => fakeAudioCtx,
    getPerfNow: () => perfMs
  });

  clock.setPlaying(true, 1000, 1.0);
  assert.equal(clock.clockSource, "performance");

  perfMs += 100;
  assert.ok(Math.abs(clock.nowMs() - 1100) < 0.01);

  // AudioContext transitions to running with a completely different time origin.
  fakeAudioCtx.state = "running";
  fakeAudioCtx.currentTime = 0.25;
  const atSwitch = clock.nowMs();
  assert.equal(clock.clockSource, "audioContext");
  assert.ok(Math.abs(atSwitch - 1100) < 0.01, "switching clock source must not jump");

  fakeAudioCtx.currentTime = 0.45;
  assert.ok(Math.abs(clock.nowMs() - 1300) < 0.01, "must extrapolate from AudioContext.currentTime");
});

test("VisemeClock hard-anchors on >40ms error and damps <=40ms error only when media advances", () => {
  let hwSec = 10;
  const clock = new VisemeClock({ getHwSec: () => hwSec });
  clock.setPlaying(true, 1000, 1.0, hwSec);

  hwSec = 10.25;
  // Predicted is 1250ms; raw is 1260ms (+10ms error <= 40ms) -> damps by 0.25 * 10 = +2.5ms
  const damped = clock.onMediaSample(1260, 1.0, hwSec);
  assert.ok(Math.abs(damped - 1252.5) < 0.001);

  // Duplicate stale media sample at 1260ms should NOT re-apply damping
  hwSec = 10.266;
  const beforeStale = clock.nowMs(hwSec);
  const afterStale = clock.onMediaSample(1260, 1.0, hwSec);
  assert.ok(Math.abs(afterStale - beforeStale) < 0.001);

  // Large jump (> 40ms) triggers immediate hard anchor
  hwSec = 10.3;
  const reset = clock.onMediaSample(5000, 1.0, hwSec);
  assert.equal(reset, 5000);
});

test("timeupdate never calls cancelAnimationFrame during playback", () => {
  const env = createFakeEnv();
  let hwSec = 0;
  const clock = new VisemeClock({ getHwSec: () => hwSec });
  bindPlayer({
    document: env.doc,
    draw: () => {},
    requestAnimationFrame: env.requestAnimationFrame,
    cancelAnimationFrame: env.cancelAnimationFrame,
    clock,
    initialClip: env.clip
  });

  env.audio.paused = false;
  env.audio.dispatch("play");
  const cancelsBefore = env.getCancelCount();

  for (let i = 1; i <= 20; i++) {
    hwSec = i * 0.25;
    env.audio.currentTime = i * 0.25;
    env.audio.dispatch("timeupdate");
    env.runNextRaf();
  }

  assert.equal(env.getCancelCount(), cancelsBefore, "timeupdate must never cancel rAF");
});

test("seek guards non-finite duration (NaN / Infinity / 0) and clamps percentage to [0, 100]", () => {
  const env = createFakeEnv();
  let hwSec = 0;
  const clock = new VisemeClock({ getHwSec: () => hwSec });
  bindPlayer({
    document: env.doc,
    draw: () => {},
    requestAnimationFrame: env.requestAnimationFrame,
    cancelAnimationFrame: env.cancelAnimationFrame,
    clock,
    initialClip: env.clip
  });

  for (const badDuration of [Number.NaN, Number.POSITIVE_INFINITY, Number.NEGATIVE_INFINITY, 0, -5]) {
    env.audio.duration = badDuration;
    env.audio.currentTime = 1.25;
    env.seek.value = "50";
    assert.doesNotThrow(() => env.seek.dispatch("input"));
    assert.equal(env.audio.currentTime, 1.25, `must not corrupt currentTime when duration=${badDuration}`);
    assert.ok(Number.isFinite(env.audio.currentTime));
  }

  env.audio.duration = 10;
  env.seek.value = "150";
  env.seek.dispatch("input");
  assert.equal(env.audio.currentTime, 10);

  env.seek.value = "-25";
  env.seek.dispatch("input");
  assert.equal(env.audio.currentTime, 0);

  env.seek.value = "50";
  env.seek.dispatch("input");
  assert.equal(env.audio.currentTime, 5);
  assert.equal(env.face.dataset.audioMs, "5000");
});

test("visibilitychange stops rAF in background and hard-anchors on first frame upon return", () => {
  const env = createFakeEnv();
  let hwSec = 0;
  const clock = new VisemeClock({ getHwSec: () => hwSec });
  const ctrl = bindPlayer({
    document: env.doc,
    draw: () => {},
    requestAnimationFrame: env.requestAnimationFrame,
    cancelAnimationFrame: env.cancelAnimationFrame,
    clock,
    initialClip: env.clip
  });

  env.audio.paused = false;
  env.audio.currentTime = 1.0;
  env.audio.dispatch("play");
  assert.ok(ctrl.getRafId() > 0);

  // Switch tab to background
  env.doc.hidden = true;
  env.doc.dispatch("visibilitychange");
  assert.equal(ctrl.getRafId(), 0, "rAF must be cancelled while hidden");

  // 120 seconds pass in background with clock drift
  hwSec = 120.5;
  env.audio.currentTime = 7.25;

  // Return to foreground: must immediately hard-anchor and render first frame synchronously
  env.doc.hidden = false;
  env.doc.dispatch("visibilitychange");
  assert.equal(env.face.dataset.audioMs, "7250");
  assert.ok(ctrl.getRafId() > 0, "rAF must resume when returning to foreground");
});

test("ratechange, #rate select, pause, and ended preserve contracts", () => {
  const env = createFakeEnv();
  let hwSec = 0;
  const clock = new VisemeClock({ getHwSec: () => hwSec });
  bindPlayer({
    document: env.doc,
    draw: () => {},
    requestAnimationFrame: env.requestAnimationFrame,
    cancelAnimationFrame: env.cancelAnimationFrame,
    clock,
    initialClip: env.clip
  });

  env.audio.paused = false;
  env.audio.currentTime = 2.0;
  env.audio.dispatch("play");

  env.rate.value = "1.5";
  env.rate.dispatch("change");
  assert.equal(env.audio.playbackRate, 1.5);
  assert.equal(env.rateLabel.textContent, "1.5x");
  assert.equal(formatRate(2), "2.0x");
  assert.equal(formatRate(0.75), "0.75x");

  hwSec = 0.2;
  assert.ok(Math.abs(clock.nowMs() - 2300) < 0.01, "extrapolation must use updated 1.5x rate");

  // Programmatic ratechange event
  env.audio.playbackRate = 0.5;
  env.audio.currentTime = 2.3;
  env.audio.dispatch("ratechange");
  assert.equal(env.rate.value, "0.5");
  assert.equal(env.rateLabel.textContent, "0.5x");

  // Pause contract
  env.audio.pause();
  assert.equal(env.face.dataset.playing, "false");
  assert.equal(env.face.dataset.shape, "REST");

  // Ended contract
  env.audio.paused = false;
  env.audio.dispatch("play");
  env.audio.ended = true;
  env.audio.currentTime = 10;
  env.audio.dispatch("ended");
  assert.equal(env.face.dataset.playing, "false");
  assert.equal(env.face.dataset.shape, "REST");
});
