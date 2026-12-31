// 【模块职责】验证声学试听房 room.js 的统一音频生命周期控制器与 -90 dBFS 混响尾音自动回收器。
// 【上下游】直接加载 model_viewer_upgrade/p18_acoustic_room/room.js 至 Node vm 沙箱，零外部依赖。
// 【不变量】300 次房间切换后未中止 fetch、活跃节点差值、活跃 rAF 差值与残留定时器均为 0。
// 【修改指南】运行 `node --test tests/test_l179_audio_lifecycle.mjs` 执行全量 T1-T5 验收。
import test from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import vm from "node:vm";
import { fileURLToPath } from "node:url";

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const ROOM_JS_PATH = path.resolve(
  __dirname,
  "../model_viewer_upgrade/p18_acoustic_room/room.js",
);
const ROOM_JS_SOURCE = fs.readFileSync(ROOM_JS_PATH, "utf8");
const SCENES = [
  "open", "stone", "wood", "metal", "water",
  "corner", "clear", "reflection", "above", "below",
];

function makeRecord(key) {
  return {
    sr: 48000,
    input_frames: 67200,
    geometry: {
      blocked: key === "stone" ? 8 : 0,
      rays: 8,
      distance: 3.25,
      detour: key === "stone" ? 4.8 : 0,
      echo_path: 5.1,
    },
    haptics: [
      [0.0, 0.12, 0.08, 0.04, 0.3, 0.2],
      [0.1, 0.22, 0.14, 0.09, 0.5, 0.4],
      [0.2, 0.18, 0.11, 0.06, 0.4, 0.3],
    ],
  };
}

function createMockNodes(sampleProvider) {
  const source = {
    stopped: 0,
    disconnected: 0,
    onended: null,
    stop() { this.stopped += 1; },
    disconnect() { this.disconnected += 1; },
  };
  const convolver = {
    buffer: new Float32Array(2048),
    disconnected: 0,
    disconnect() { this.disconnected += 1; },
  };
  const gain = {
    disconnected: 0,
    disconnect() { this.disconnected += 1; },
  };
  const analyser = {
    fftSize: 256,
    disconnected: 0,
    disconnect() { this.disconnected += 1; },
    getFloatTimeDomainData(buf) {
      const val = sampleProvider ? sampleProvider() : 0;
      if (Array.isArray(val)) {
        for (let i = 0; i < buf.length; i++) buf[i] = val[i % val.length];
      } else {
        buf.fill(val);
      }
    },
  };
  return { source, convolver, gain, analyser };
}

function createSandbox(fetchHandler) {
  let nowMs = 1000, nextRafId = 1, nextIntervalId = 1, actuatorResetCalls = 0;
  const activeRafs = new Map(), activeIntervals = new Map();
  const canvasOps = [], audioCtxInstances = [];
  const windowListeners = new Map(), docListeners = new Map();

  const actuator = {
    playEffect: () => Promise.resolve(),
    reset: () => { actuatorResetCalls += 1; return Promise.resolve(); },
  };
  const canvasCtx = {
    fillStyle: "", strokeStyle: "", lineWidth: 1,
    fillRect(x, y, w, h) {
      canvasOps.push({ op: "fillRect", fillStyle: this.fillStyle, x, y, w, h });
    },
    beginPath() { canvasOps.push({ op: "beginPath" }); },
    moveTo() {},
    lineTo() {},
    stroke() { canvasOps.push({ op: "stroke", strokeStyle: this.strokeStyle }); },
  };
  const audioEl = {
    src: "", paused: true, ended: false, currentTime: 0,
    loadCalls: 0, pauseCalls: 0, removeAttributeCalls: [],
    onplay: null, onpause: null, onended: null,
    removeAttribute(name) {
      this.removeAttributeCalls.push(name);
      if (name === "src") this.src = "";
    },
    load() { this.loadCalls += 1; },
    pause() {
      this.pauseCalls += 1;
      const wasPlaying = !this.paused;
      this.paused = true;
      if (wasPlaying && typeof this.onpause === "function") this.onpause();
    },
    play() {
      this.paused = false;
      this.ended = false;
      if (typeof this.onplay === "function") this.onplay();
      return Promise.resolve();
    },
  };
  const elements = {
    audio: audioEl,
    plot: { width: 720, height: 166, dataset: {}, getContext: () => canvasCtx },
    scene: { value: "open", onchange: null },
    play: { disabled: true, onclick: null },
    stop: { onclick: null },
    strength: { value: "50", oninput: null },
    pct: { textContent: "0%" },
    device: { textContent: "" },
    geometry: { textContent: "" },
    status: { textContent: "" },
  };

  class MockAudioContext {
    constructor() {
      this.state = "running";
      this.resumeCalls = 0;
      this.closeCalls = 0;
      audioCtxInstances.push(this);
    }
    resume() { this.resumeCalls += 1; this.state = "running"; return Promise.resolve(); }
    close() { this.closeCalls += 1; this.state = "closed"; return Promise.resolve(); }
  }
  class MockDate extends Date {
    static now() { return nowMs; }
  }

  const addListener = (map) => (type, fn) => {
    if (!map.has(type)) map.set(type, []);
    map.get(type).push(fn);
  };
  const contextObj = {
    console, Math, Number, String, Array, Set, Map, Object, Promise, Error,
    Float32Array, Boolean, AbortController, Date: MockDate,
    AudioContext: MockAudioContext,
    document: {
      hidden: false,
      getElementById: (id) => elements[id],
      addEventListener: addListener(docListeners),
    },
    window: { addEventListener: addListener(windowListeners) },
    navigator: { getGamepads: () => [{ vibrationActuator: actuator }] },
    requestAnimationFrame(cb) {
      const id = nextRafId++;
      activeRafs.set(id, cb);
      return id;
    },
    cancelAnimationFrame(id) { activeRafs.delete(id); },
    setInterval(cb, ms) {
      const id = nextIntervalId++;
      activeIntervals.set(id, { cb, ms, nextAt: nowMs + ms });
      return id;
    },
    clearInterval(id) { activeIntervals.delete(id); },
    fetch: fetchHandler,
  };
  contextObj.globalThis = contextObj;
  vm.runInNewContext(ROOM_JS_SOURCE, contextObj, { filename: "room.js" });

  function advanceTime(deltaMs) {
    const target = nowMs + deltaMs;
    while (nowMs < target) {
      let nextTick = target;
      for (const timer of activeIntervals.values()) {
        if (timer.nextAt < nextTick) nextTick = timer.nextAt;
      }
      nowMs = nextTick;
      for (const [id, timer] of Array.from(activeIntervals.entries())) {
        if (activeIntervals.has(id) && timer.nextAt <= nowMs) {
          timer.nextAt = nowMs + timer.ms;
          timer.cb();
        }
      }
    }
  }

  return {
    document: contextObj.document,
    elements,
    canvasOps,
    activeRafs,
    activeIntervals,
    audioCtxInstances,
    lifecycle: contextObj.__P18_ACOUSTIC_LIFECYCLE__,
    getActuatorResetCalls: () => actuatorResetCalls,
    advanceTime,
    dispatchWindow: (t) => (windowListeners.get(t) || []).forEach((fn) => fn()),
    dispatchDocument: (t) => (docListeners.get(t) || []).forEach((fn) => fn()),
  };
}

async function flushMicrotasks(turns = 6) {
  for (let i = 0; i < turns; i++) await Promise.resolve();
}

const summaryMetrics = { unabortedFetches: -1, activeNodeDelta: -1, activeRafDelta: -1 };

test("T1: 300 consecutive room switches abort all superseded fetches and reclaim all audio nodes and handles", async () => {
  const pendingRequests = [], allSignals = [];
  const env = createSandbox((url, opts = {}) => {
    const signal = opts.signal;
    allSignals.push(signal);
    return new Promise((resolve, reject) => {
      const abortErr = Object.assign(new Error("Aborted"), { name: "AbortError" });
      if (signal?.aborted) { reject(abortErr); return; }
      signal?.addEventListener("abort", () => reject(abortErr), { once: true });
      pendingRequests.push({ url, signal, resolve, reject });
    });
  });

  const baselineNodes = env.lifecycle.getSnapshot().trackedNodeCount;
  const baselineRafs = env.activeRafs.size;
  const createdNodeSets = [];
  const ctx0 = env.lifecycle.ensureAudioContext();
  assert.ok(ctx0, "AudioContext should be instantiated");

  for (let i = 0; i < 300; i++) {
    const nodes = createMockNodes(() => 0.01);
    env.lifecycle.trackNode(nodes.source, "source");
    env.lifecycle.trackNode(nodes.convolver, "convolver");
    env.lifecycle.trackNode(nodes.gain, "gain");
    env.lifecycle.trackNode(nodes.analyser, "analyser");
    createdNodeSets.push(nodes);

    env.elements.scene.value = SCENES[i % SCENES.length];
    env.elements.scene.onchange();
    assert.strictEqual(env.lifecycle.ensureAudioContext(), ctx0);
  }

  const unabortedFetches = allSignals.slice(0, 300).filter((s) => !s?.aborted).length;
  assert.equal(unabortedFetches, 0, "All 300 superseded fetches must be aborted");

  const finalReq = pendingRequests[pendingRequests.length - 1];
  const finalKey = finalReq.url.replace(/\.json$/, "");
  finalReq.resolve({ ok: true, json: async () => makeRecord(finalKey) });
  await flushMicrotasks();

  for (const nodes of createdNodeSets) {
    assert.equal(nodes.source.stopped, 1);
    assert.equal(nodes.source.disconnected, 1);
    assert.equal(nodes.convolver.disconnected, 1);
    assert.equal(nodes.convolver.buffer, null);
    assert.equal(nodes.gain.disconnected, 1);
    assert.equal(nodes.analyser.disconnected, 1);
  }

  const snap = env.lifecycle.getSnapshot();
  const activeNodeDelta = snap.trackedNodeCount - baselineNodes;
  const activeRafDelta = env.activeRafs.size - baselineRafs;
  assert.equal(snap.trackedNodeCount, 0);
  assert.equal(activeNodeDelta, 0);
  assert.equal(activeRafDelta, 0);
  assert.equal(env.activeIntervals.size, 0);
  assert.equal(env.audioCtxInstances.length, 1);

  summaryMetrics.unabortedFetches = unabortedFetches;
  summaryMetrics.activeNodeDelta = activeNodeDelta;
  summaryMetrics.activeRafDelta = activeRafDelta;
});

test("T2: failed room switch clears audio/canvas state and AbortError from stale switch does not clobber active room", async () => {
  let stoneStatus = 500;
  const env = createSandbox((url, opts = {}) => {
    const key = url.replace(/\.json$/, "");
    if (key === "stone" && stoneStatus === 500) {
      return Promise.resolve({ ok: false, status: 500 });
    }
    if (key === "open_slow") {
      return new Promise((_resolve, reject) => {
        const abortErr = Object.assign(new Error("Aborted"), { name: "AbortError" });
        opts.signal?.addEventListener(
          "abort",
          () => Promise.resolve().then(() => reject(abortErr)),
          { once: true },
        );
      });
    }
    return Promise.resolve({ ok: true, json: async () => makeRecord(key) });
  });

  await flushMicrotasks();
  assert.equal(env.elements.audio.src, "open.wav");
  assert.equal(env.elements.plot.dataset.case, "open");
  assert.equal(env.elements.play.disabled, false);

  const loadBeforeFail = env.elements.audio.loadCalls;
  env.canvasOps.length = 0;

  env.elements.scene.value = "stone";
  await env.elements.scene.onchange();
  await flushMicrotasks();

  assert.ok(env.elements.audio.removeAttributeCalls.includes("src"));
  assert.equal(env.elements.audio.src, "");
  assert.ok(env.elements.audio.loadCalls > loadBeforeFail);
  assert.equal(env.elements.plot.dataset.case, "");
  assert.equal(env.elements.play.disabled, true);
  assert.ok(env.elements.status.textContent.length > 0);
  assert.equal(env.canvasOps.length, 1);
  assert.deepEqual(env.canvasOps[0], {
    op: "fillRect", fillStyle: "#1b1920", x: 0, y: 0, w: 720, h: 166,
  });

  stoneStatus = 200;
  env.elements.scene.value = "open_slow";
  const stalePromise = env.elements.scene.onchange();
  env.elements.scene.value = "stone";
  const freshPromise = env.elements.scene.onchange();
  await Promise.all([stalePromise, freshPromise]);
  await flushMicrotasks();

  assert.equal(env.elements.plot.dataset.case, "stone");
  assert.equal(env.elements.audio.src, "stone.wav");
  assert.equal(env.elements.play.disabled, false);
});

test("T3: stop, native pause, ended, and visibilitychange all cancel rAF immediately and reset motor", async () => {
  const env = createSandbox((url) =>
    Promise.resolve({ ok: true, json: async () => makeRecord(url.replace(/\.json$/, "")) }),
  );
  await flushMicrotasks();

  async function startPlayback() {
    env.elements.audio.currentTime = 0.12;
    await env.elements.audio.play();
    assert.equal(env.activeRafs.size, 1);
    assert.ok(env.lifecycle.getSnapshot().raf !== 0);
  }

  for (const trigger of [
    () => env.elements.stop.onclick(),
    () => env.elements.audio.pause(),
    () => { env.elements.audio.ended = true; env.elements.audio.onended(); },
    () => {
      env.elements.audio.ended = false;
      env.document.hidden = false;
      env.dispatchDocument("visibilitychange");
      assert.equal(env.activeRafs.size, 1);
      env.document.hidden = true;
      env.dispatchDocument("visibilitychange");
      env.document.hidden = false;
    },
  ]) {
    await startPlayback();
    const resetsBefore = env.getActuatorResetCalls();
    trigger();
    assert.equal(env.activeRafs.size, 0);
    assert.equal(env.lifecycle.getSnapshot().raf, 0);
    assert.ok(env.getActuatorResetCalls() > resetsBefore);
  }
});

test("T4: -90 dBFS reverb tail decay auto-reclaims nodes after TAIL_HOLD_MS and enforces TAIL_MAX_MS cap", async () => {
  const env = createSandbox((url) =>
    Promise.resolve({ ok: true, json: async () => makeRecord(url.replace(/\.json$/, "")) }),
  );
  await flushMicrotasks();

  let currentSample = 0.01;
  const nodesA = createMockNodes(() => currentSample);
  env.lifecycle.trackNode(nodesA.source, "source");
  env.lifecycle.trackNode(nodesA.convolver, "convolver");
  env.lifecycle.trackNode(nodesA.gain, "gain");
  env.lifecycle.trackNode(nodesA.analyser, "analyser");

  env.elements.audio.ended = true;
  env.elements.audio.onended();
  assert.equal(env.lifecycle.getSnapshot().hasTailMonitor, true);

  // First 150 ms at -40 dBFS: nodes remain active.
  env.advanceTime(150);
  assert.equal(env.lifecycle.getSnapshot().trackedNodeCount, 4);
  assert.notEqual(nodesA.convolver.buffer, null);

  // Drop to -96 dBFS (1.58e-5 < 3.1623e-5) with NaN sample resilience.
  currentSample = [1.58e-5, Number.NaN, 1.58e-5, Number.POSITIVE_INFINITY];
  env.advanceTime(200);
  assert.equal(env.lifecycle.getSnapshot().trackedNodeCount, 4);

  env.advanceTime(100);
  assert.equal(env.lifecycle.getSnapshot().trackedNodeCount, 0);
  assert.equal(env.lifecycle.getSnapshot().hasTailMonitor, false);
  assert.equal(env.activeIntervals.size, 0);
  assert.equal(nodesA.source.stopped, 1);
  assert.equal(nodesA.source.disconnected, 1);
  assert.equal(nodesA.convolver.disconnected, 1);
  assert.equal(nodesA.convolver.buffer, null);
  assert.equal(nodesA.gain.disconnected, 1);
  assert.equal(nodesA.analyser.disconnected, 1);

  // Continuous non-silent tail (-40 dBFS) hits TAIL_MAX_MS (8000 ms) hard cap.
  const nodesB = createMockNodes(() => 0.01);
  env.lifecycle.trackNode(nodesB.source, "source");
  env.lifecycle.trackNode(nodesB.convolver, "convolver");
  env.lifecycle.trackNode(nodesB.gain, "gain");
  env.lifecycle.trackNode(nodesB.analyser, "analyser");
  env.lifecycle.startTailDecayMonitor(nodesB.analyser);

  env.advanceTime(7950);
  assert.equal(env.lifecycle.getSnapshot().trackedNodeCount, 4);
  env.advanceTime(50);
  assert.equal(env.lifecycle.getSnapshot().trackedNodeCount, 0);
  assert.equal(env.lifecycle.getSnapshot().hasTailMonitor, false);
  assert.equal(env.activeIntervals.size, 0);
  assert.equal(nodesB.convolver.buffer, null);
  assert.equal(nodesB.source.stopped, 1);
});

test("T5: pagehide aborts in-flight fetch, cancels rAF, reclaims all nodes, and closes persistent AudioContext", async () => {
  const signals = [];
  let allowResolve = true;
  const env = createSandbox((url, opts = {}) => {
    signals.push(opts.signal);
    if (allowResolve) {
      return Promise.resolve({ ok: true, json: async () => makeRecord(url.replace(/\.json$/, "")) });
    }
    return new Promise((_resolve, reject) => {
      const abortErr = Object.assign(new Error("Aborted"), { name: "AbortError" });
      opts.signal?.addEventListener("abort", () => reject(abortErr), { once: true });
    });
  });

  await flushMicrotasks();
  env.elements.audio.currentTime = 0.15;
  env.elements.play.onclick();
  await flushMicrotasks();
  assert.equal(env.activeRafs.size, 1);
  assert.equal(env.audioCtxInstances.length, 1);

  allowResolve = false;
  env.elements.scene.value = "stone";
  env.elements.scene.onchange();
  const inFlightSignal = signals[signals.length - 1];
  assert.equal(inFlightSignal.aborted, false);

  const unloadNodes = createMockNodes(() => 0.01);
  env.lifecycle.trackNode(unloadNodes.source, "source");
  env.lifecycle.trackNode(unloadNodes.convolver, "convolver");
  env.lifecycle.trackNode(unloadNodes.gain, "gain");
  env.lifecycle.trackNode(unloadNodes.analyser, "analyser");

  env.dispatchWindow("pagehide");
  await flushMicrotasks();

  assert.equal(inFlightSignal.aborted, true);
  assert.equal(env.activeRafs.size, 0);
  assert.equal(env.lifecycle.getSnapshot().raf, 0);
  assert.equal(env.lifecycle.getSnapshot().trackedNodeCount, 0);
  assert.equal(env.activeIntervals.size, 0);
  assert.equal(unloadNodes.source.stopped, 1);
  assert.equal(unloadNodes.convolver.buffer, null);
  assert.equal(env.audioCtxInstances[0].closeCalls, 1);
  assert.equal(env.lifecycle.getSnapshot().audioContextState, null);

  console.log(
    `L179_ACCEPTANCE_SUMMARY unabortedFetches=${summaryMetrics.unabortedFetches} activeNodeDelta=${summaryMetrics.activeNodeDelta} activeRafDelta=${summaryMetrics.activeRafDelta}`,
  );
});
