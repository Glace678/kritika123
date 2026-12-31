// 【模块职责】呈现工坊同一真实音频、几何报告、触觉时间轴及内嵌 IR/IIR 数值稳态守卫。
// 【上下游】只取本机已选静态场景；普通音频控件、可选手柄双马达出口与全局稳态内核接口。
// 【不变量】零强度、停止、切换失焦都复位；IR 峰值 <= -0.1 dBFS、二阶 IIR 极点半径 <= 0.999、画布坐标 100% 有限。
// 【修改指南】不要扩为系统 HID 或拆出额外浏览器 .js；修改后运行 node --check 与 node --test test_l179_ir_iir_stability.mjs。
const DENORMAL_THRESHOLD = 1e-24;
const PEAK_CEILING_LINEAR = 0.988553;
const MAX_POLE_RADIUS = 0.999;
const JURY_EPS = 5e-7;
const MIN_DISTANCE_METERS = 0.25;
const DEFAULT_MAX_SAMPLE_RATE = 384000;

const isFiniteNum = (v) => typeof v === "number" && Number.isFinite(v);
const positiveOption = (v, fallback) => (isFiniteNum(v) && v > 0 ? v : fallback);
const nonNegInt = (v) => (isFiniteNum(v) && v >= 0 ? Math.trunc(v) : 0);
const positiveFiniteOrZero = (v) => (isFiniteNum(v) && v > 0 ? v : 0);

function flushDenormal(value) {
  if (!isFiniteNum(value) || Math.abs(value) < DENORMAL_THRESHOLD) {
    return 0;
  }
  return value;
}
function clampFinite(value, minVal, maxVal) {
  if (!isFiniteNum(value)) {
    return minVal;
  }
  return Math.min(maxVal, Math.max(minVal, value));
}
function formatSampleRateKHz(sr) {
  if (!isFiniteNum(sr) || sr <= 0) {
    return null;
  }
  const khz = sr / 1000;
  const text = Number.isInteger(khz) ? String(khz) : String(Number(khz.toFixed(3)));
  return text + " kHz";
}
function isSampleRateValid(sr, opts) {
  if (!isFiniteNum(sr) || sr <= 0) {
    return false;
  }
  return sr >= positiveOption(opts.minSampleRate, 0) && sr <= positiveOption(opts.maxSampleRate, DEFAULT_MAX_SAMPLE_RATE);
}
function buildDegradedIr(len, sampleRate, ceiling, fallbackMode, counts) {
  const outLen = Math.max(1, len);
  const out = new Float32Array(outLen);
  let peak = 0, rms = 0;
  const mode = fallbackMode === "impulse" ? "impulse" : "silence";
  if (mode === "impulse") {
    const imp = Math.min(1, ceiling);
    out[0] = Math.fround(imp) <= ceiling ? imp : ceiling - 1e-7;
    peak = Math.abs(out[0]);
    rms = Math.sqrt((peak * peak) / outLen);
  }
  return {
    ok: true, reason: null, sampleRate, samples: out, gain: 0, peak, rms, degraded: true,
    fallback: mode, sanitizedNonFiniteCount: counts.nonFinite, flushedDenormalCount: counts.denormal,
  };
}
function cleanIrSamples(samples, len) {
  const clean = new Float64Array(len);
  const counts = { nonFinite: 0, denormal: 0 };
  let sumSq = 0, rawPeak = 0;
  for (let i = 0; i < len; i++) {
    const v = samples[i];
    if (!isFiniteNum(v)) {
      counts.nonFinite += 1;
    } else if (v !== 0 && Math.abs(v) < DENORMAL_THRESHOLD) {
      counts.denormal += 1;
    } else {
      clean[i] = v;
      sumSq += v * v;
      rawPeak = Math.max(rawPeak, Math.abs(v));
    }
  }
  return { clean, counts, sumSq, rawPeak };
}
function applyIrGain(clean, gain, peakCeiling) {
  const out = new Float32Array(clean.length);
  let outSumSq = 0, outPeak = 0;
  for (let i = 0; i < clean.length; i++) {
    out[i] = clampFinite(flushDenormal(clean[i] * gain), -peakCeiling, peakCeiling);
    if (Math.abs(out[i]) > peakCeiling) {
      out[i] = Math.sign(out[i]) * (peakCeiling - 1e-7);
    }
    const s = out[i];
    outSumSq += s * s;
    outPeak = Math.max(outPeak, Math.abs(s));
  }
  return { out, outPeak, outRms: Math.sqrt(outSumSq / clean.length) };
}
function sanitizeIrBuffer(samples, sampleRate, options) {
  const opts = options && typeof options === "object" ? options : {};
  if (!isSampleRateValid(sampleRate, opts)) {
    return {
      ok: false, reason: "invalid_sample_rate", sampleRate: null,
      samples: new Float32Array(0), gain: 0, peak: 0, rms: 0, degraded: true,
    };
  }
  const targetRms = positiveOption(opts.targetRms, 0.25);
  const peakCeiling = positiveOption(opts.peakCeiling, PEAK_CEILING_LINEAR);
  const maxGain = positiveOption(opts.maxGain, 4.0);
  const fallbackMode = opts.emptyFallback === "impulse" ? "impulse" : "silence";
  const len = samples && typeof samples.length === "number" ? samples.length : 0;
  const { clean, counts, sumSq, rawPeak } = cleanIrSamples(samples, len);
  if (len === 0 || rawPeak === 0) {
    return buildDegradedIr(len, sampleRate, peakCeiling, fallbackMode, counts);
  }
  const rmsGain = targetRms / Math.max(Math.sqrt(sumSq / len), 1e-12);
  const peakGain = peakCeiling / Math.max(rawPeak, 1e-12);
  const gain = Math.min(rmsGain, peakGain, maxGain);
  const { out, outPeak, outRms } = applyIrGain(clean, gain, peakCeiling);
  return {
    ok: true, reason: null, sampleRate, samples: out, gain, peak: outPeak, rms: outRms,
    degraded: false, fallback: null,
    sanitizedNonFiniteCount: counts.nonFinite, flushedDenormalCount: counts.denormal,
  };
}
function computeMaxPoleRadius(a1, a2) {
  const disc = a1 * a1 - 4 * a2;
  if (!Number.isFinite(disc)) {
    return Infinity;
  }
  if (disc < 0) {
    return Math.sqrt(Math.max(0, a2));
  }
  const sq = Math.sqrt(disc);
  return Math.max(Math.abs((-a1 + sq) / 2), Math.abs((-a1 - sq) / 2));
}
function passesJury(a1, a2, eps) {
  return isFiniteNum(a1) && isFiniteNum(a2) && Math.abs(a2) < 1 - eps && Math.abs(a1) < 1 + a2 - eps;
}
function zeroBiquadResult() {
  return {
    b0: 0, b1: 0, b2: 0, a1: 0, a2: 0,
    maxPoleRadius: 0, stable: true, projected: true, fallback: "zero",
  };
}
function projectBiquadPoles(a1, a2, rMax) {
  const disc = a1 * a1 - 4 * a2;
  if (!Number.isFinite(disc)) {
    return null;
  }
  if (disc < 0) {
    const r = Math.sqrt(Math.max(0, a2));
    if (r > rMax) {
      const s = rMax / r;
      return { a1: a1 * s, a2: rMax * rMax };
    }
    return { a1, a2 };
  }
  const sq = Math.sqrt(disc);
  const p1 = clampFinite((-a1 + sq) / 2, -rMax, rMax);
  const p2 = clampFinite((-a1 - sq) / 2, -rMax, rMax);
  return { a1: -(p1 + p2), a2: p1 * p2 };
}
function stabilizeBiquadCoeffs(coeffs, options) {
  const src = coeffs && typeof coeffs === "object" ? coeffs : {};
  const { b0, b1, b2, a1, a2 } = src;
  if ([b0, b1, b2, a1, a2].some((v) => !isFiniteNum(v))) {
    return zeroBiquadResult();
  }
  const opts = options && typeof options === "object" ? options : {};
  const rMax = clampFinite(positiveOption(opts.rMax, MAX_POLE_RADIUS), 0.01, MAX_POLE_RADIUS);
  const eps = positiveOption(opts.eps, JURY_EPS);
  const origRadius = computeMaxPoleRadius(a1, a2);
  if (origRadius <= rMax && passesJury(a1, a2, eps)) {
    return {
      b0, b1, b2, a1, a2,
      maxPoleRadius: origRadius, projected: false, stable: true, fallback: null,
    };
  }
  const next = projectBiquadPoles(a1, a2, rMax);
  if (!next) {
    return zeroBiquadResult();
  }
  const finalRadius = computeMaxPoleRadius(next.a1, next.a2);
  if (!passesJury(next.a1, next.a2, eps) || !Number.isFinite(finalRadius)) {
    return zeroBiquadResult();
  }
  return {
    b0, b1, b2, a1: next.a1, a2: next.a2,
    maxPoleRadius: finalRadius, projected: true, stable: true, fallback: null,
  };
}
class GuardedBiquad {
  constructor(coeffs, options) {
    Object.assign(this, { b0: 0, b1: 0, b2: 0, a1: 0, a2: 0, h1: 0, h2: 0, lastStability: null });
    if (coeffs) {
      this.setCoeffs(coeffs, options);
    }
  }
  reset() {
    this.h1 = 0;
    this.h2 = 0;
  }
  setCoeffs(coeffs, options) {
    const st = stabilizeBiquadCoeffs(coeffs, options);
    Object.assign(this, { b0: st.b0, b1: st.b1, b2: st.b2, a1: st.a1, a2: st.a2, lastStability: st });
    return st;
  }
  process(x) {
    if (!isFiniteNum(x)) {
      this.reset();
      return 0;
    }
    const y = this.b0 * x + this.h1;
    if (!Number.isFinite(y)) {
      this.reset();
      return 0;
    }
    const nextH1 = flushDenormal(this.b1 * x - this.a1 * y + this.h2);
    const nextH2 = flushDenormal(this.b2 * x - this.a2 * y);
    if (!Number.isFinite(nextH1) || !Number.isFinite(nextH2)) {
      this.reset();
      return 0;
    }
    this.h1 = nextH1;
    this.h2 = nextH2;
    return flushDenormal(y);
  }
}
function sanitizeGeometry(rawGeo) {
  const g = rawGeo && typeof rawGeo === "object" ? rawGeo : {};
  const validDist = isFiniteNum(g.distance) && g.distance >= MIN_DISTANCE_METERS;
  return {
    ...g, blocked: nonNegInt(g.blocked), rays: nonNegInt(g.rays),
    distance: validDist ? g.distance : MIN_DISTANCE_METERS, distanceClamped: !validDist,
    detour: positiveFiniteOrZero(g.detour), echo_path: positiveFiniteOrZero(g.echo_path),
  };
}
function sanitizeHaptics(rawHaptics) {
  if (!Array.isArray(rawHaptics)) {
    return [];
  }
  const out = [];
  for (let i = 0; i < rawHaptics.length; i++) {
    const row = rawHaptics[i];
    if (!Array.isArray(row)) {
      continue;
    }
    const cleanRow = [0, 0, 0, 0, 0, 0];
    for (let k = 0; k < 6; k++) {
      const val = flushDenormal(Number(row[k]));
      cleanRow[k] = val > 0 ? val : 0;
    }
    out.push(cleanRow);
  }
  return out;
}
function sanitizeAcousticRecord(raw) {
  if (!raw || typeof raw !== "object") {
    throw new Error("声学记录格式无效，已拒绝加载。");
  }
  if (!isFiniteNum(raw.sr) || raw.sr <= 0) {
    throw new Error("声学记录采样率无效，已拒绝加载。");
  }
  if (!isFiniteNum(raw.input_frames) || raw.input_frames <= 0) {
    throw new Error("声学记录帧数无效，已拒绝加载。");
  }
  return {
    ...raw, sr: raw.sr, input_frames: raw.input_frames,
    geometry: sanitizeGeometry(raw.geometry), haptics: sanitizeHaptics(raw.haptics),
  };
}
globalThis.__p18AcousticStability = Object.freeze({
  DENORMAL_THRESHOLD, PEAK_CEILING_LINEAR, MAX_POLE_RADIUS,
  flushDenormal, formatSampleRateKHz, sanitizeIrBuffer,
  stabilizeBiquadCoeffs, GuardedBiquad, sanitizeAcousticRecord,
});

const el = (k) => (typeof document !== "undefined" ? document.getElementById(k) : null);
const audio = el("audio"), plot = el("plot"), select = el("scene");
let record = null, version = 0, last = -1, raf = 0, activeActuator = null;

function formatMetersOrNone(value) {
  return isFiniteNum(value) && value > 0 ? value.toFixed(2) + " 米" : "无";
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
  if (audio) {
    audio.pause();
    audio.currentTime = 0;
  }
  resetMotor();
  if (typeof cancelAnimationFrame === "function") {
    cancelAnimationFrame(raf);
  }
}
function scanHapticsPeak(all) {
  let peak = 0.009;
  for (let i = 0; i < all.length; i++) {
    const row = all[i];
    for (let k = 1; k <= 3; k++) {
      const v = row[k];
      if (isFiniteNum(v) && v > peak) {
        peak = v;
      }
    }
  }
  return peak;
}
function drawBandCurve(c, all, bandIdx, d, peak, w, h) {
  c.strokeStyle = ["#ffc386", "#8dd6bf", "#c3adff"][bandIdx];
  c.lineWidth = 2;
  c.beginPath();
  for (let i = 0; i < all.length; i++) {
    const row = all[i];
    const t = isFiniteNum(row[0]) ? row[0] : 0;
    const amp = positiveFiniteOrZero(row[bandIdx + 1]);
    const x = clampFinite(12 + ((w - 24) * t) / d, 12, w - 12);
    const y = clampFinite(h - 16 - ((h - 34) * amp) / peak, 18, h - 16);
    if (i === 0) {
      c.moveTo(x, y);
    } else {
      c.lineTo(x, y);
    }
  }
  c.stroke();
}
function draw(time) {
  if (!plot) {
    return;
  }
  const c = plot.getContext("2d"), w = plot.width, h = plot.height;
  c.fillStyle = "#1b1920";
  c.fillRect(0, 0, w, h);
  if (!record || !Array.isArray(record.haptics) || record.haptics.length === 0) {
    return;
  }
  const d = record.input_frames / record.sr;
  if (!Number.isFinite(d) || d <= 0) {
    return;
  }
  const peak = scanHapticsPeak(record.haptics);
  for (let k = 0; k < 3; k++) {
    drawBandCurve(c, record.haptics, k, d, peak, w, h);
  }
  const cursorX = clampFinite(12 + (w - 24) * Math.min(1, positiveFiniteOrZero(time) / d), 12, w - 12);
  c.fillStyle = "#fff6dc";
  c.fillRect(cursorX, 6, 1.5, h - 12);
}
function frame() {
  if (!record) {
    return;
  }
  const time = Number.isFinite(audio.currentTime) ? audio.currentTime : 0;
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
      duration: 40, startDelay: 0,
      strongMagnitude: v[4] * power, weakMagnitude: v[5] * power,
    })
    .then(() => { el("device").textContent = "已请求系统双马达；网页不能测量真实振幅。"; })
    .catch(() => { el("device").textContent = "设备未接受这次双马达请求。"; });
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
    const clean = sanitizeAcousticRecord(r);
    record = clean;
    const g = clean.geometry;
    el("geometry").textContent =
      "阻挡 " + g.blocked + "/" + g.rays + " 条探测线 · 直达 " + g.distance.toFixed(2) +
      " 米 · 绕行 " + formatMetersOrNone(g.detour) + " · 早反射 " + formatMetersOrNone(g.echo_path);
    audio.src = key + ".wav";
    audio.load();
    draw(0);
    el("play").disabled = false;
    el("status").textContent =
      formatSampleRateKHz(clean.sr) + " 立体声 · " + clean.haptics.length + " 个频谱时刻 · 本机自制音源";
    plot.dataset.case = key;
    plot.dataset.hapticFrames = String(clean.haptics.length);
  } catch (e) {
    record = null;
    el("play").disabled = true;
    draw(0);
    el("status").textContent = e && e.message ? e.message : "声学数据异常，已停止加载。";
  }
}
if (typeof document !== "undefined" && document.getElementById?.("audio")) {
  el("strength").oninput = () => {
    el("pct").textContent = el("strength").value + "%";
    if (Number(el("strength").value) === 0) {
      resetMotor();
    }
  };
  el("play").onclick = () => {
    audio.currentTime = 0;
    audio.play().catch((e) => { el("status").textContent = e.message; });
  };
  el("stop").onclick = stop;
  select.onchange = choose;
  audio.onplay = () => { cancelAnimationFrame(raf); frame(); };
  audio.onpause = resetMotor;
  audio.onended = resetMotor;
  if (typeof window !== "undefined" && window.addEventListener) {
    window.addEventListener("blur", resetMotor);
  }
  if (document.addEventListener) {
    document.addEventListener("visibilitychange", () => { if (document.hidden) { stop(); } });
  }
  choose();
}
