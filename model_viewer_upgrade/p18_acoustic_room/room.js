// 【模块职责】呈现工坊同一真实音频、几何报告、触觉时间轴与 -0.1 dBFS 前端主总线硬限幅防护。
// 【上下游】只取本机已选静态场景；音频经 WebAudio 主总线安全限幅后输出，手柄保持可选标准双马达出口。
// 【不变量】输出峰值严格 <= -0.1 dBFS 且零非有限样本；零强度、停止、切换失焦都复位。
// 【修改指南】保持单文件自包含与严格 CSP 兼容；验证运行 node --test tests/test_l179_master_limiter.mjs。
const MASTER_CEILING_DBFS = -0.1;
const MASTER_CEILING_LINEAR = Math.fround(0.988553);
const MIN_ACOUSTIC_DISTANCE_M = 0.25;
const MAX_ACOUSTIC_DISTANCE_M = 90.0;
const MAX_CONCURRENT_VOICES = 64;
const SUBNORMAL_FLOOR = 1e-24;
const HARD_LIMITER_CURVE_SAMPLES = 4097;

function sanitizeSample(x) {
  if (!Number.isFinite(x) || Math.abs(x) < SUBNORMAL_FLOOR) {
    return 0;
  }
  return x;
}

function clampAcousticDistance(distanceMeters) {
  if (!Number.isFinite(distanceMeters) || distanceMeters < MIN_ACOUSTIC_DISTANCE_M) {
    return MIN_ACOUSTIC_DISTANCE_M;
  }
  return Math.min(MAX_ACOUSTIC_DISTANCE_M, distanceMeters);
}

function computeNearFieldGain(distanceMeters, refDistance = 1.0, maxGain = 4.0) {
  const safeDistance = clampAcousticDistance(distanceMeters);
  const safeRef = Number.isFinite(refDistance) && refDistance > 0 ? refDistance : 1.0;
  const safeMax = Number.isFinite(maxGain) && maxGain > 0 ? maxGain : 4.0;
  const raw = safeRef / safeDistance;
  return Math.min(safeMax, Math.max(0, raw));
}

function computeVoiceBudgetGain(activeVoices) {
  if (!Number.isFinite(activeVoices) || activeVoices < 1) {
    return 1.0;
  }
  const clamped = Math.min(MAX_CONCURRENT_VOICES, Math.floor(activeVoices));
  return 1.0 / Math.sqrt(Math.max(1, clamped));
}

function resolveSafeCeiling(ceiling) {
  if (!Number.isFinite(ceiling) || ceiling <= 0) {
    return MASTER_CEILING_LINEAR;
  }
  return Math.fround(Math.min(MASTER_CEILING_LINEAR, ceiling));
}

function createHardLimiterCurve(
  samples = HARD_LIMITER_CURVE_SAMPLES,
  ceiling = MASTER_CEILING_LINEAR,
) {
  let count = HARD_LIMITER_CURVE_SAMPLES;
  if (Number.isFinite(samples) && samples >= 3) {
    const rounded = Math.floor(samples);
    count = rounded % 2 === 0 ? rounded + 1 : rounded;
  }
  const safeCeiling = resolveSafeCeiling(ceiling);
  const curve = new Float32Array(count);
  const denom = count - 1;
  for (let i = 0; i < count; i++) {
    const x = (i * 2) / denom - 1;
    const clamped = Math.max(-safeCeiling, Math.min(safeCeiling, x));
    curve[i] = sanitizeSample(clamped);
  }
  return curve;
}

function applyMasterLimiterSample(sample, ceiling = MASTER_CEILING_LINEAR) {
  const clean = sanitizeSample(sample);
  const safeCeiling = resolveSafeCeiling(ceiling);
  return Math.max(-safeCeiling, Math.min(safeCeiling, clean));
}

function setAudioParam(param, value, now) {
  if (!param || !Number.isFinite(value)) {
    return;
  }
  param.value = value;
  if (typeof param.setValueAtTime === "function" && Number.isFinite(now)) {
    param.setValueAtTime(value, now);
  }
}

function configureCompressor(compressor, now) {
  setAudioParam(compressor.threshold, -6, now);
  setAudioParam(compressor.knee, 6, now);
  setAudioParam(compressor.ratio, 20, now);
  setAudioParam(compressor.attack, 0.001, now);
  setAudioParam(compressor.release, 0.08, now);
}

function disconnectNode(node) {
  if (node && typeof node.disconnect === "function") {
    node.disconnect();
  }
}

function buildLimiterNodes(audioCtx, ceiling, now) {
  const mixBus = audioCtx.createGain();
  const voiceBudgetGain = audioCtx.createGain();
  const compressor = audioCtx.createDynamicsCompressor();
  const hardLimiter = audioCtx.createWaveShaper();
  setAudioParam(mixBus.gain, 1.0, now);
  configureCompressor(compressor, now);
  hardLimiter.curve = createHardLimiterCurve(HARD_LIMITER_CURVE_SAMPLES, ceiling);
  hardLimiter.oversample = "none";
  mixBus.connect(voiceBudgetGain);
  voiceBudgetGain.connect(compressor);
  compressor.connect(hardLimiter);
  hardLimiter.connect(audioCtx.destination);
  return { mixBus, voiceBudgetGain, compressor, hardLimiter };
}

function disposeLimiterBus(bus, attachedSources) {
  for (const src of attachedSources) {
    disconnectNode(src);
  }
  attachedSources.length = 0;
  disconnectNode(bus.mixBus);
  disconnectNode(bus.voiceBudgetGain);
  disconnectNode(bus.compressor);
  disconnectNode(bus.hardLimiter);
  bus.mixBus = null;
  bus.voiceBudgetGain = null;
  bus.compressor = null;
  bus.hardLimiter = null;
}

function attachUniqueMediaElement(audioCtx, mixBus, mediaSources, attachedSources, mediaEl) {
  const existing = mediaSources.get(mediaEl);
  if (existing) {
    return existing;
  }
  const source = audioCtx.createMediaElementSource(mediaEl);
  source.connect(mixBus);
  mediaSources.set(mediaEl, source);
  attachedSources.push(source);
  return source;
}

function createMasterLimiterBus(audioCtx, options = {}) {
  if (!audioCtx || typeof audioCtx.createGain !== "function") {
    throw new TypeError("createMasterLimiterBus requires a valid AudioContext");
  }
  const now = Number.isFinite(audioCtx.currentTime) ? audioCtx.currentTime : 0;
  const nodes = buildLimiterNodes(audioCtx, resolveSafeCeiling(options.ceiling), now);
  let activeVoices = Number.isFinite(options.activeVoices) ? options.activeVoices : 1;
  let distance = clampAcousticDistance(options.distance === undefined ? 1.0 : options.distance);
  let disposed = false;
  const mediaSources = new WeakMap();
  const attachedSources = [];

  function applyBudgetGain() {
    if (disposed) return 0;
    const gain = computeVoiceBudgetGain(activeVoices) * computeNearFieldGain(distance);
    const t = Number.isFinite(audioCtx.currentTime) ? audioCtx.currentTime : 0;
    setAudioParam(nodes.voiceBudgetGain.gain, gain, t);
    return gain;
  }

  applyBudgetGain();
  const bus = {
    context: audioCtx,
    ...nodes,
    attachMediaElement(mediaEl) {
      if (!mediaEl || disposed) return null;
      return attachUniqueMediaElement(audioCtx, nodes.mixBus, mediaSources, attachedSources, mediaEl);
    },
    setActiveVoices(count) {
      activeVoices = count;
      return applyBudgetGain();
    },
    setDistance(distanceMeters) {
      distance = clampAcousticDistance(distanceMeters);
      return applyBudgetGain();
    },
    resume() {
      if (!disposed && audioCtx.state === "suspended" && typeof audioCtx.resume === "function") {
        return Promise.resolve(audioCtx.resume());
      }
      return Promise.resolve();
    },
    dispose() {
      if (!disposed) {
        disposed = true;
        disposeLimiterBus(bus, attachedSources);
      }
    },
  };
  return bus;
}

const el = (k) => document.getElementById(k);
let audio = null, plot = null, select = null, masterBus = null, masterAudioCtx = null;
let currentDistanceM = 1.0, record = null, version = 0, last = -1, raf = 0, activeActuator = null;

function clampAudioVolume(mediaEl) {
  if (!mediaEl || !Number.isFinite(mediaEl.volume)) {
    return;
  }
  if (mediaEl.volume > MASTER_CEILING_LINEAR) {
    mediaEl.volume = MASTER_CEILING_LINEAR;
  }
}

function ensureMasterBus() {
  if (masterBus) {
    masterBus.resume().catch((err) => {
      console.warn?.("AudioContext resume failed:", err);
    });
    return masterBus;
  }
  const AudioCtx = globalThis.AudioContext || globalThis.webkitAudioContext;
  if (!AudioCtx || !audio) {
    clampAudioVolume(audio);
    return null;
  }
  try {
    masterAudioCtx = new AudioCtx();
    masterBus = createMasterLimiterBus(masterAudioCtx, {
      activeVoices: 1,
      distance: currentDistanceM,
    });
    masterBus.attachMediaElement(audio);
    masterBus.resume().catch((err) => {
      console.warn?.("AudioContext resume failed:", err);
    });
    return masterBus;
  } catch (err) {
    console.warn?.("Falling back to native audio element:", err);
    clampAudioVolume(audio);
    return null;
  }
}

function formatMeters(value) {
  if (Number.isFinite(value) && value > 0) {
    return value.toFixed(2) + " 米";
  }
  return "无";
}

function resetMotor() {
  if (activeActuator?.reset) {
    activeActuator.reset().catch(() => {
      el("device").textContent = "设备未接受复位。";
    });
  }
  activeActuator = null;
  last = -1;
}
function stop() {
  audio.pause();
  audio.currentTime = 0;
  resetMotor();
  cancelAnimationFrame(raf);
}
function draw(time) {
  const c = plot.getContext("2d"),
    w = plot.width,
    h = plot.height;
  c.fillStyle = "#1b1920";
  c.fillRect(0, 0, w, h);
  if (!record) {
    return;
  }
  const all = record.haptics,
    d = record.input_frames / record.sr;
  const peak = Math.max(0.009, ...all.flatMap((x) => x.slice(1, 4)));
  for (let k = 0; k < 3; k++) {
    c.strokeStyle = ["#ffc386", "#8dd6bf", "#c3adff"][k];
    c.lineWidth = 2;
    c.beginPath();
    all.forEach((row, i) => {
      const x = 12 + ((w - 24) * row[0]) / d,
        y = h - 16 - ((h - 34) * row[k + 1]) / peak;
      if (i === 0) {
        c.moveTo(x, y);
      } else {
        c.lineTo(x, y);
      }
    });
    c.stroke();
  }
  const x = 12 + (w - 24) * Math.min(1, time / d);
  c.fillStyle = "#fff6dc";
  c.fillRect(x, 6, 1.5, h - 12);
}
function frame() {
  if (!record) {
    return;
  }
  const time = audio.currentTime;
  plot.dataset.playing = time >= 0.09 ? "yes" : "no";
  plot.dataset.seconds = time.toFixed(3);
  draw(time);
  const i = record.haptics.findLastIndex((x) => x[0] <= time);
  if (i !== last && i >= 0) {
    pulse(i);
  }
  if (!audio.paused && !audio.ended) {
    raf = requestAnimationFrame(frame);
  }
}
function pulse(i) {
  last = i;
  const power = Number(el("strength").value) / 100;
  if (power === 0 || document.hidden) {
    return;
  }
  const pad = Array.from(navigator.getGamepads?.() || []).find(
    (x) => x?.vibrationActuator?.playEffect,
  );
  if (!pad) {
    el("device").textContent = "未检测到支持标准双马达的手柄；未发出振动。";
    return;
  }
  activeActuator = pad.vibrationActuator;
  const v = record.haptics[i];
  activeActuator
    .playEffect("dual-rumble", {
      duration: 40,
      startDelay: 0,
      strongMagnitude: v[4] * power,
      weakMagnitude: v[5] * power,
    })
    .then(() => {
      el("device").textContent = "已请求系统双马达；网页不能测量真实振幅。";
    })
    .catch(() => {
      el("device").textContent = "设备未接受这次双马达请求。";
    });
}
async function choose() {
  stop();
  record = null;
  const n = ++version;
  el("play").disabled = true;
  const key = select.value;
  try {
    const res = await fetch(key + ".json");
    if (!res.ok) {
      throw new Error("请用 --p18-acoustics 指定本机已核对的声学库。");
    }
    const r = await res.json();
    if (n !== version) {
      return;
    }
    record = r;
    const g = r.geometry;
    const safeDistance = clampAcousticDistance(g.distance);
    currentDistanceM = safeDistance;
    if (masterBus) {
      masterBus.setDistance(safeDistance);
    }
    el("geometry").textContent =
      "阻挡 " +
      g.blocked +
      "/" +
      g.rays +
      " 条探测线 · 直达 " +
      safeDistance.toFixed(2) +
      " 米 · 绕行 " +
      formatMeters(g.detour) +
      " · 早反射 " +
      formatMeters(g.echo_path);
    audio.src = key + ".wav";
    audio.load();
    draw(0);
    el("play").disabled = false;
    el("status").textContent =
      "48 kHz 立体声 · " + r.haptics.length + " 个频谱时刻 · 本机自制音源";
    plot.dataset.case = key;
    plot.dataset.hapticFrames = String(r.haptics.length);
  } catch (e) {
    el("status").textContent = e.message;
  }
}
function initAcousticRoom() {
  audio = el("audio");
  plot = el("plot");
  select = el("scene");
  if (!audio || !plot || !select) {
    return;
  }
  el("strength").oninput = () => {
    el("pct").textContent = el("strength").value + "%";
    if (Number(el("strength").value) === 0) {
      resetMotor();
    }
  };
  el("play").onclick = () => {
    ensureMasterBus();
    audio.currentTime = 0;
    audio.play().catch((e) => {
      el("status").textContent = e.message;
    });
  };
  el("stop").onclick = stop;
  select.onchange = choose;
  audio.onplay = () => {
    ensureMasterBus();
    cancelAnimationFrame(raf);
    frame();
  };
  audio.onpause = resetMotor;
  audio.onended = resetMotor;
  window.addEventListener("blur", resetMotor);
  document.addEventListener("visibilitychange", () => {
    if (document.hidden) {
      stop();
    }
  });
  choose();
}

globalThis.__p18AcousticLimiter = Object.freeze({
  MASTER_CEILING_DBFS,
  MASTER_CEILING_LINEAR,
  MIN_ACOUSTIC_DISTANCE_M,
  MAX_ACOUSTIC_DISTANCE_M,
  MAX_CONCURRENT_VOICES,
  sanitizeSample,
  clampAcousticDistance,
  computeNearFieldGain,
  computeVoiceBudgetGain,
  createHardLimiterCurve,
  applyMasterLimiterSample,
  createMasterLimiterBus,
  initAcousticRoom,
});

if (typeof document !== "undefined" && document.getElementById?.("audio")) {
  initAcousticRoom();
}
