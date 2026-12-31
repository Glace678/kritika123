// 【模块职责】以只读硬件时钟锚点外推与周期性阻尼校准驱动嘴形采样，保留原生音频播放契约。
// 【上下游】同源恢复的固定 clip 时间轴、原声播放/寻位/倍速；更新可见姿态、时间、倍速和置信度。
// 【不变量】暂停、结束、后台不积累动画时间；连续播放零时间反跳；错误文件不在初始化时替换声音。
// 【修改指南】运行 `node --test test_l178_viseme_clock.mjs` 验证 30 分钟漂移、百次 Seek 与 DOM 契约。
import { draw } from "./face.js";

const DEFAULT_DAMPING = 0.25;
const DEFAULT_HARD_RESET_MS = 40;

function toNonNegativeFinite(value, fallback = 0) {
  if (!Number.isFinite(value) || value < 0) {
    return fallback;
  }
  return value;
}

function toPositiveFinite(value, fallback = 1) {
  if (!Number.isFinite(value) || value <= 0) {
    return fallback;
  }
  return value;
}

export function formatRate(rate) {
  const safe = toPositiveFinite(rate, 1);
  return safe.toFixed(2).replace(/0$/, "") + "x";
}

export class VisemeClock {
  constructor(options = {}) {
    this.damping = toPositiveFinite(options.damping, DEFAULT_DAMPING);
    this.hardResetThresholdMs = toPositiveFinite(
      options.hardResetThresholdMs,
      DEFAULT_HARD_RESET_MS
    );
    this.customGetHwSec = typeof options.getHwSec === "function" ? options.getHwSec : null;
    this.getAudioContext =
      typeof options.getAudioContext === "function" ? options.getAudioContext : null;
    this.getPerfNow =
      typeof options.getPerfNow === "function"
        ? options.getPerfNow
        : () => (typeof performance !== "undefined" ? performance.now() : Date.now());
    this.audioCtx = null;
    this.audioContextDisabled = false;
    this.resumePending = false;
    this.anchorAudioMs = 0;
    this.anchorHwSec = 0;
    this.clockSource = "uninitialized";
    this.rate = 1;
    this.playing = false;
    this.lastRawAudioMs = 0;
    this.lastOutputMs = 0;
    this.anchor(0, 1);
  }

  ensureAudioContext() {
    if (this.getAudioContext) {
      return this.getAudioContext();
    }
    if (this.audioCtx || this.audioContextDisabled) {
      return this.audioCtx;
    }
    const Ctor = globalThis.AudioContext || globalThis.webkitAudioContext;
    if (typeof Ctor !== "function") {
      this.audioContextDisabled = true;
      return null;
    }
    try {
      this.audioCtx = new Ctor();
    } catch (_err) {
      this.audioContextDisabled = true;
      this.audioCtx = null;
    }
    return this.audioCtx;
  }

  tryResumeAudioContext() {
    const ctx = this.ensureAudioContext();
    if (!ctx || ctx.state !== "suspended" || typeof ctx.resume !== "function") {
      return;
    }
    Promise.resolve(ctx.resume()).catch(() => {
      this.resumePending = true;
    });
  }

  readHardwareClock(overrideHwSec) {
    if (Number.isFinite(overrideHwSec)) {
      return { hwSec: overrideHwSec, source: "override" };
    }
    if (this.customGetHwSec) {
      const hwSec = this.customGetHwSec();
      if (Number.isFinite(hwSec)) {
        return { hwSec, source: "custom" };
      }
    }
    const ctx = this.audioCtx || (this.getAudioContext ? this.getAudioContext() : null);
    if (ctx && ctx.state === "running" && Number.isFinite(ctx.currentTime)) {
      return { hwSec: ctx.currentTime, source: "audioContext" };
    }
    const perfMs = this.getPerfNow();
    return { hwSec: toNonNegativeFinite(perfMs, 0) / 1000, source: "performance" };
  }

  anchor(rawAudioMs, rate = this.rate, overrideHwSec) {
    const safeMs = toNonNegativeFinite(rawAudioMs, this.anchorAudioMs);
    const safeRate = toPositiveFinite(rate, this.rate);
    const { hwSec, source } = this.readHardwareClock(overrideHwSec);
    this.anchorAudioMs = safeMs;
    this.anchorHwSec = hwSec;
    this.clockSource = source;
    this.rate = safeRate;
    this.lastRawAudioMs = safeMs;
    this.lastOutputMs = safeMs;
    return safeMs;
  }

  setPlaying(isPlaying, rawAudioMs, rate = this.rate, overrideHwSec) {
    this.playing = Boolean(isPlaying);
    if (rawAudioMs !== undefined) {
      return this.anchor(rawAudioMs, rate, overrideHwSec);
    }
    return this.nowMs(overrideHwSec);
  }

  predictRaw(hwSec) {
    const dtSec = Math.max(0, hwSec - this.anchorHwSec);
    return this.anchorAudioMs + dtSec * 1000 * this.rate;
  }

  nowMs(overrideHwSec) {
    if (!this.playing) {
      return this.anchorAudioMs;
    }
    const { hwSec, source } = this.readHardwareClock(overrideHwSec);
    if (source !== this.clockSource) {
      this.anchorAudioMs = this.lastOutputMs;
      this.anchorHwSec = hwSec;
      this.clockSource = source;
      return this.lastOutputMs;
    }
    const predictedMs = this.predictRaw(hwSec);
    const monotonicMs = Math.max(this.lastOutputMs, predictedMs);
    this.lastOutputMs = monotonicMs;
    return monotonicMs;
  }

  onMediaSample(rawAudioMs, rate = this.rate, overrideHwSec) {
    if (!Number.isFinite(rawAudioMs) || rawAudioMs < 0) {
      return this.lastOutputMs;
    }
    const safeRate = toPositiveFinite(rate, this.rate);
    if (!this.playing || safeRate !== this.rate) {
      return this.anchor(rawAudioMs, safeRate, overrideHwSec);
    }
    const { hwSec, source } = this.readHardwareClock(overrideHwSec);
    if (source !== this.clockSource) {
      return this.anchor(rawAudioMs, safeRate, overrideHwSec);
    }
    const predictedMs = this.predictRaw(hwSec);
    const err = rawAudioMs - predictedMs;
    if (Math.abs(err) > this.hardResetThresholdMs) {
      return this.anchor(rawAudioMs, safeRate, overrideHwSec);
    }
    if (rawAudioMs > this.lastRawAudioMs) {
      this.anchorAudioMs = Math.max(0, predictedMs + this.damping * err);
      this.anchorHwSec = hwSec;
      this.lastRawAudioMs = rawAudioMs;
    }
    return this.nowMs(overrideHwSec);
  }
}

export function sampleCue(clip, ms) {
  let lo = 0;
  let hi = clip.cues.length;
  while (lo + 1 < hi) {
    const m = (lo + hi) >> 1;
    if (clip.cues[m][0] * 10 <= ms) {
      lo = m;
    } else {
      hi = m;
    }
  }
  const [tick, kind, conf] = clip.cues[lo];
  const prior = lo > 0 ? clip.cues[lo - 1][1] : 0;
  let t = Math.max(0, Math.min(1, (ms - tick * 10) / 35));
  t = t * t * (3 - 2 * t);
  return [prior, kind, t, conf];
}

function createRenderer(ctx) {
  const { audio, face, clock, drawFn, $ } = ctx;

  function currentDisplayMs(playing) {
    const rawMs = toNonNegativeFinite(audio.currentTime * 1000, 0);
    if (!playing) {
      return rawMs;
    }
    const ms = clock.nowMs();
    if (Number.isFinite(audio.duration) && audio.duration > 0) {
      return Math.min(ms, audio.duration * 1000);
    }
    return ms;
  }

  return function render() {
    if (!ctx.clip) {
      return;
    }
    const playing = !audio.paused && !audio.ended;
    const ms = currentDisplayMs(playing);
    const [a, b, t, conf] = playing ? sampleCue(ctx.clip, ms) : [0, 0, 1, 0];
    drawFn(face, a, b, t);
    face.dataset.playing = String(playing);
    face.dataset.shape = ctx.clip.shape_names[b];
    face.dataset.speaking = String(playing && b !== 0);
    face.dataset.audioMs = String(Math.round(ms));
    $("mouth").textContent = ctx.clip.shape_names[b];
    $("time").textContent = Math.round(ms) + " ms";
    $("confidence").textContent = playing ? "置信档 " + conf + "/15" : "静止";
  };
}

function wireControls(ctx, actions) {
  const { audio, seekEl, rateEl, clock, $ } = ctx;

  $("start").addEventListener("click", () => {
    clock.tryResumeAudioContext();
    audio.currentTime = 0;
    clock.anchor(0, audio.playbackRate);
    audio.play().catch((e) => {
      $("status").textContent = e.message;
    });
  });

  $("pause").addEventListener("click", () => audio.pause());

  $("continue").addEventListener("click", () => {
    clock.tryResumeAudioContext();
    audio.play().catch((e) => {
      $("status").textContent = e.message;
    });
  });

  seekEl.addEventListener("input", actions.handleSeekInput);
  if (rateEl) {
    rateEl.addEventListener("change", actions.handleRateSelect);
  }
}

function wireMediaEvents(ctx, actions) {
  const { doc, audio, face, seekEl, clock } = ctx;

  audio.addEventListener("loadedmetadata", () => {
    if (Number.isFinite(audio.duration) && audio.duration > 0) {
      face.dataset.durationMs = String(Math.round(audio.duration * 1000));
      seekEl.disabled = false;
    }
  });

  ["play", "playing"].forEach((k) =>
    audio.addEventListener(k, () => {
      clock.tryResumeAudioContext();
      clock.setPlaying(true, audio.currentTime * 1000, audio.playbackRate);
      actions.syncAndEnsureLoop();
    })
  );

  ["pause", "ended"].forEach((k) =>
    audio.addEventListener(k, () => {
      clock.setPlaying(false, audio.currentTime * 1000, audio.playbackRate);
      actions.stopLoop();
      actions.render();
    })
  );

  ["seeking", "seeked"].forEach((k) =>
    audio.addEventListener(k, () => {
      clock.anchor(audio.currentTime * 1000, audio.playbackRate);
      actions.syncAndEnsureLoop();
    })
  );

  audio.addEventListener("ratechange", () => {
    clock.anchor(audio.currentTime * 1000, audio.playbackRate);
    actions.updateRateDisplay();
    actions.render();
  });

  audio.addEventListener("timeupdate", () => {
    clock.onMediaSample(audio.currentTime * 1000, audio.playbackRate);
  });

  doc.addEventListener("visibilitychange", () => {
    if (doc.hidden) {
      actions.stopLoop();
      return;
    }
    clock.anchor(audio.currentTime * 1000, audio.playbackRate);
    actions.syncAndEnsureLoop();
  });
}

function createActions(ctx) {
  const { doc, audio, seekEl, rateEl, rateLabel, clock, rafRequest, rafCancel } = ctx;
  const render = createRenderer(ctx);

  function stopLoop() {
    if (ctx.raf) {
      rafCancel(ctx.raf);
      ctx.raf = 0;
    }
  }

  function loop() {
    ctx.raf = 0;
    render();
    if (!audio.paused && !audio.ended && !doc.hidden) {
      ctx.raf = rafRequest(loop);
    }
  }

  function syncAndEnsureLoop() {
    if (doc.hidden || audio.paused || audio.ended) {
      stopLoop();
      render();
      return;
    }
    render();
    if (!ctx.raf) {
      ctx.raf = rafRequest(loop);
    }
  }

  function updateRateDisplay() {
    const rate = toPositiveFinite(audio.playbackRate, 1);
    if (rateLabel) {
      rateLabel.textContent = formatRate(rate);
    }
    if (rateEl && rateEl.options) {
      const target = String(rate);
      const hasOption = Array.from(rateEl.options).some((opt) => opt.value === target);
      if (hasOption) {
        rateEl.value = target;
      }
    }
  }

  function handleSeekInput() {
    if (!Number.isFinite(audio.duration) || audio.duration <= 0) {
      return;
    }
    const rawPct = Number(seekEl.value);
    if (!Number.isFinite(rawPct)) {
      return;
    }
    const pct = Math.max(0, Math.min(100, rawPct));
    const targetSec = (audio.duration * pct) / 100;
    audio.currentTime = targetSec;
    clock.anchor(targetSec * 1000, audio.playbackRate);
    syncAndEnsureLoop();
  }

  function handleRateSelect() {
    const nextRate = Number(rateEl.value);
    if (!Number.isFinite(nextRate) || nextRate <= 0) {
      return;
    }
    audio.playbackRate = nextRate;
    clock.anchor(audio.currentTime * 1000, nextRate);
    updateRateDisplay();
    render();
  }

  return { render, stopLoop, syncAndEnsureLoop, updateRateDisplay, handleSeekInput, handleRateSelect };
}

export function bindPlayer(env = {}) {
  const doc = env.document || document;
  const $ = (id) => doc.getElementById(id);
  const ctx = {
    doc,
    $,
    face: $("face"),
    audio: $("voice"),
    seekEl: $("seek"),
    rateEl: $("rate"),
    rateLabel: $("rate-label"),
    drawFn: env.draw || draw,
    rafRequest: env.requestAnimationFrame || ((fn) => globalThis.requestAnimationFrame(fn)),
    rafCancel: env.cancelAnimationFrame || ((id) => globalThis.cancelAnimationFrame(id)),
    fetchFn: env.fetch || ((...args) => globalThis.fetch(...args)),
    clock: env.clock || new VisemeClock(),
    clip: env.initialClip || null,
    raf: 0
  };
  const actions = createActions(ctx);

  async function init() {
    const reply = await ctx.fetchFn("cues");
    if (!reply.ok) {
      throw new Error("未载入已核对的本机声轨和口型；不会使用占位配音。");
    }
    ctx.clip = await reply.json();
    ctx.audio.src = "voice";
    if (typeof ctx.audio.load === "function") {
      ctx.audio.load();
    }
    $("start").disabled = false;
    $("pause").disabled = false;
    $("continue").disabled = false;
    $("status").textContent = "已载入 " + ctx.clip.key + "，按原声音频时钟播放。";
    actions.updateRateDisplay();
    actions.render();
  }

  wireControls(ctx, actions);
  wireMediaEvents(ctx, actions);
  ctx.drawFn(ctx.face, 0, 0, 1);
  actions.updateRateDisplay();

  return {
    clock: ctx.clock,
    init,
    render: actions.render,
    setClip(nextClip) {
      ctx.clip = nextClip;
    },
    getRafId() {
      return ctx.raf;
    }
  };
}

if (typeof document !== "undefined" && document.getElementById("face")) {
  const controller = bindPlayer();
  controller.init().catch((e) => {
    const statusEl = document.getElementById("status");
    if (statusEl) {
      statusEl.textContent = e.message;
    }
  });
}
