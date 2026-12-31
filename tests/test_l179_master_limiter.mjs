import test from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import vm from "node:vm";

const ROOM_JS_PATH = path.resolve(
  "model_viewer_upgrade/p18_acoustic_room/room.js",
);

function loadRoomInSandbox(extraGlobals = {}) {
  const source = fs.readFileSync(ROOM_JS_PATH, "utf8");
  const sandbox = {
    console,
    Math,
    Number,
    Object,
    Array,
    Float32Array,
    WeakMap,
    Promise,
    TypeError,
    Error,
    ...extraGlobals,
  };
  sandbox.globalThis = sandbox;
  vm.runInNewContext(source, sandbox, { filename: "room.js" });
  return sandbox;
}

function createMockAudioParam(initial = 0) {
  return {
    value: initial,
    scheduled: [],
    setValueAtTime(v, t) {
      assert.ok(Number.isFinite(v), `AudioParam received non-finite value: ${v}`);
      assert.ok(Number.isFinite(t), `AudioParam received non-finite time: ${t}`);
      this.value = v;
      this.scheduled.push({ value: v, time: t });
    },
  };
}

function createMockNode(kind, extra = {}) {
  return {
    kind,
    connections: [],
    disconnectedCount: 0,
    connect(target) {
      this.connections.push(target);
      return target;
    },
    disconnect() {
      this.disconnectedCount += 1;
    },
    ...extra,
  };
}

function createMockAudioContext() {
  const destination = { kind: "destination" };
  let mediaElementSourceCalls = 0;
  let resumeCalls = 0;
  const ctx = {
    state: "suspended",
    currentTime: 0,
    destination,
    get mediaElementSourceCalls() {
      return mediaElementSourceCalls;
    },
    get resumeCalls() {
      return resumeCalls;
    },
    resume() {
      resumeCalls += 1;
      this.state = "running";
      return Promise.resolve();
    },
    createGain() {
      return createMockNode("gain", { gain: createMockAudioParam(1) });
    },
    createDynamicsCompressor() {
      return createMockNode("compressor", {
        threshold: createMockAudioParam(-24),
        knee: createMockAudioParam(30),
        ratio: createMockAudioParam(12),
        attack: createMockAudioParam(0.003),
        release: createMockAudioParam(0.25),
      });
    },
    createWaveShaper() {
      return createMockNode("waveshaper", {
        curve: null,
        oversample: "4x",
      });
    },
    createMediaElementSource(el) {
      mediaElementSourceCalls += 1;
      if (mediaElementSourceCalls > 1) {
        throw new Error("InvalidStateError: HTMLMediaElement already connected");
      }
      return createMockNode("mediaElementSource", { mediaElement: el });
    },
  };
  return ctx;
}

test("room.js loads cleanly in Node VM without DOM and exposes frozen limiter API", () => {
  const sandbox = loadRoomInSandbox();
  const api = sandbox.__p18AcousticLimiter;
  assert.ok(api, "__p18AcousticLimiter should be defined on globalThis");
  assert.ok(Object.isFrozen(api), "__p18AcousticLimiter should be frozen");
  assert.equal(api.MASTER_CEILING_DBFS, -0.1);
  assert.ok(api.MASTER_CEILING_LINEAR <= 0.988553);
  const dbfs = 20 * Math.log10(api.MASTER_CEILING_LINEAR);
  assert.ok(dbfs <= -0.1, `Expected <= -0.1 dBFS, got ${dbfs}`);
  assert.equal(api.MIN_ACOUSTIC_DISTANCE_M, 0.25);
  assert.equal(api.MAX_ACOUSTIC_DISTANCE_M, 90.0);
  assert.equal(api.MAX_CONCURRENT_VOICES, 64);
});

test("1. Master bus topology, compressor params, oversample=none, and hard limiter curve", () => {
  const { __p18AcousticLimiter: api } = loadRoomInSandbox();
  const mockCtx = createMockAudioContext();
  const bus = api.createMasterLimiterBus(mockCtx, { activeVoices: 1, distance: 1.0 });

  assert.deepEqual(bus.mixBus.connections, [bus.voiceBudgetGain]);
  assert.deepEqual(bus.voiceBudgetGain.connections, [bus.compressor]);
  assert.deepEqual(bus.compressor.connections, [bus.hardLimiter]);
  assert.deepEqual(bus.hardLimiter.connections, [mockCtx.destination]);

  assert.equal(bus.compressor.threshold.value, -6);
  assert.equal(bus.compressor.knee.value, 6);
  assert.equal(bus.compressor.ratio.value, 20);
  assert.equal(bus.compressor.attack.value, 0.001);
  assert.equal(bus.compressor.release.value, 0.08);

  assert.equal(bus.hardLimiter.oversample, "none");
  assert.ok(bus.hardLimiter.curve instanceof Float32Array);
  assert.equal(bus.hardLimiter.curve.length, 4097);
  assert.equal(bus.hardLimiter.curve[2048], 0);

  for (let i = 0; i < bus.hardLimiter.curve.length; i++) {
    const v = bus.hardLimiter.curve[i];
    assert.ok(Number.isFinite(v), `Non-finite curve value at ${i}`);
    assert.ok(
      Math.abs(v) <= 0.988553,
      `Curve sample ${v} at ${i} exceeds -0.1 dBFS ceiling`,
    );
  }
});

test("2. attachMediaElement is idempotent and avoids duplicate createMediaElementSource", () => {
  const { __p18AcousticLimiter: api } = loadRoomInSandbox();
  const mockCtx = createMockAudioContext();
  const bus = api.createMasterLimiterBus(mockCtx);
  const mockAudio = { tagName: "AUDIO" };

  const first = bus.attachMediaElement(mockAudio);
  const second = bus.attachMediaElement(mockAudio);

  assert.equal(first, second);
  assert.equal(mockCtx.mediaElementSourceCalls, 1);
  assert.deepEqual(first.connections, [bus.mixBus]);
});

test("3. 0 dBFS full-scale sine/square and non-finite sample sweep stay <= -0.1 dBFS", () => {
  const { __p18AcousticLimiter: api } = loadRoomInSandbox();
  let peak = 0;
  for (let i = 0; i < 4096; i++) {
    const sine = Math.sin((2 * Math.PI * i) / 64);
    const square = i % 2 === 0 ? 1.0 : -1.0;
    for (const raw of [sine, square]) {
      const y = api.applyMasterLimiterSample(raw);
      assert.ok(Number.isFinite(y));
      peak = Math.max(peak, Math.abs(y));
    }
  }
  assert.ok(peak <= 0.988553, `Peak ${peak} exceeded 0.988553`);
  assert.ok(20 * Math.log10(peak) <= -0.1);

  for (const edge of [NaN, Infinity, -Infinity, 1e-30, -1e-30, 0]) {
    const y = api.applyMasterLimiterSample(edge);
    assert.equal(y, 0);
  }
});

test("4. Near-field distance -> 0 and non-finite distance clamping", () => {
  const { __p18AcousticLimiter: api } = loadRoomInSandbox();
  const extremes = [0, -1, -5, 1e-9, NaN, Infinity, -Infinity, 120];
  for (const d of extremes) {
    const clamped = api.clampAcousticDistance(d);
    assert.ok(Number.isFinite(clamped), `Distance ${d} produced non-finite ${clamped}`);
    assert.ok(clamped >= 0.25 && clamped <= 90.0, `Distance ${d} clamped to ${clamped}`);

    const nearGain = api.computeNearFieldGain(d);
    assert.ok(Number.isFinite(nearGain), `Gain for ${d} was non-finite`);
    assert.ok(nearGain >= 0 && nearGain <= 4.0, `Gain ${nearGain} out of bounds`);

    const out = api.applyMasterLimiterSample(1.0 * nearGain);
    assert.ok(Number.isFinite(out));
    assert.ok(Math.abs(out) <= 0.988553, `Output ${out} exceeded ceiling`);
  }
});

test("5. 64-voice concurrent in-phase full-scale impulse stays <= -0.1 dBFS", () => {
  const { __p18AcousticLimiter: api } = loadRoomInSandbox();
  const budget64 = api.computeVoiceBudgetGain(64);
  assert.equal(budget64, 0.125);
  assert.equal(api.computeVoiceBudgetGain(1), 1.0);
  assert.equal(api.computeVoiceBudgetGain(0), 1.0);
  assert.equal(api.computeVoiceBudgetGain(NaN), 1.0);
  assert.equal(api.computeVoiceBudgetGain(256), 0.125);

  let peak = 0;
  for (let sampleIdx = 0; sampleIdx < 1024; sampleIdx++) {
    let summed = 0;
    for (let v = 0; v < 64; v++) {
      summed += 1.0;
    }
    const scaled = summed * budget64 * api.computeNearFieldGain(0);
    const out = api.applyMasterLimiterSample(scaled);
    assert.ok(Number.isFinite(out));
    peak = Math.max(peak, Math.abs(out));
  }
  assert.ok(peak <= 0.988553, `64-voice peak ${peak} exceeded 0.988553`);
  assert.ok(20 * Math.log10(peak) <= -0.1);
});

test("6. dispose() disconnects all created nodes and is idempotent", () => {
  const { __p18AcousticLimiter: api } = loadRoomInSandbox();
  const mockCtx = createMockAudioContext();
  const bus = api.createMasterLimiterBus(mockCtx);
  const mockAudio = { tagName: "AUDIO" };
  const source = bus.attachMediaElement(mockAudio);

  const nodes = [source, bus.mixBus, bus.voiceBudgetGain, bus.compressor, bus.hardLimiter];
  bus.dispose();
  bus.dispose();

  for (const node of nodes) {
    assert.equal(node.disconnectedCount, 1, `Node ${node.kind} should disconnect once`);
  }
  assert.equal(bus.mixBus, null);
  assert.equal(bus.voiceBudgetGain, null);
  assert.equal(bus.compressor, null);
  assert.equal(bus.hardLimiter, null);
});

test("7. Browser fallback clamps native audio.volume and sanitizes non-finite geometry display", async () => {
  const elements = {
    audio: {
      volume: 1.0,
      currentTime: 0,
      paused: true,
      ended: false,
      pause() {
        this.paused = true;
      },
      load() {},
      play() {
        this.paused = false;
        return Promise.resolve();
      },
    },
    plot: {
      width: 720,
      height: 166,
      dataset: {},
      getContext() {
        return {
          fillRect() {},
          beginPath() {},
          moveTo() {},
          lineTo() {},
          stroke() {},
        };
      },
    },
    scene: { value: "open" },
    play: { disabled: false },
    stop: {},
    strength: { value: "0" },
    pct: { textContent: "0%" },
    device: { textContent: "" },
    geometry: { textContent: "" },
    status: { textContent: "" },
  };

  const sandbox = loadRoomInSandbox({
    document: {
      hidden: false,
      getElementById: (id) => elements[id] || null,
      addEventListener() {},
    },
    window: { addEventListener() {} },
    navigator: {},
    cancelAnimationFrame() {},
    requestAnimationFrame() {
      return 1;
    },
    fetch: async () => ({
      ok: true,
      async json() {
        return {
          sr: 48000,
          input_frames: 67200,
          haptics: [[0, 0.1, 0.2, 0.3, 0, 0]],
          geometry: {
            blocked: 8,
            rays: 8,
            distance: 0,
            detour: Infinity,
            echo_path: NaN,
          },
        };
      },
    }),
  });

  await new Promise((resolve) => setTimeout(resolve, 10));
  assert.ok(elements.geometry.textContent.includes("8/8"));
  assert.ok(elements.geometry.textContent.includes("0.25 米"));
  assert.ok(!elements.geometry.textContent.includes("Infinity"));
  assert.ok(!elements.geometry.textContent.includes("NaN"));

  elements.play.onclick();
  assert.ok(
    elements.audio.volume <= sandbox.__p18AcousticLimiter.MASTER_CEILING_LINEAR,
    "Fallback without AudioContext must clamp audio.volume to <= MASTER_CEILING_LINEAR",
  );
});
