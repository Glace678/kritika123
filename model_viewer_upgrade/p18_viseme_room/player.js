// 【模块职责】以 HTMLAudioElement 的 currentTime 而非累加的浏览器帧时钟采样嘴形。
// 【上下游】同源恢复的固定 clip 时间轴、原声播放/寻位；更新可见姿态、时间和置信度。
// 【不变量】暂停、结束、后台不积累动画时间；错误文件不在初始化时替换声音。
// 【修改指南】10 ms 分格只定义采样率，不代表识别每种语言每个辅音的真实准确率。
import { draw, VISEME_SHAPES, resolveVisemeIndex } from "./face.js";
const DEFAULT_HOP_MS = 10;
const TRANSITION_MS = 35;
const MAX_CONFIDENCE = 15;
const VALID_SHAPE_SET = new Set(VISEME_SHAPES);
const $ = (id) => (typeof document !== "undefined" ? document.getElementById(id) : null);
let face = null;
let audio = null;
let clip = null;
let raf = 0;
function isValidVisemeInput(value) {
  if (typeof value === "number") {
    return Number.isInteger(value) && value >= 0 && value < VISEME_SHAPES.length;
  }
  if (typeof value === "string") {
    return VALID_SHAPE_SET.has(value.trim().toUpperCase());
  }
  return false;
}
function parseHopMs(rawHop) {
  if (typeof rawHop === "number" && Number.isFinite(rawHop) && rawHop > 0) {
    return { hopMs: rawHop, warned: false };
  }
  return { hopMs: DEFAULT_HOP_MS, warned: rawHop !== undefined };
}
function parseShapeNames(rawNames) {
  if (Array.isArray(rawNames) && rawNames.length === VISEME_SHAPES.length) {
    const valid = rawNames.every((name) => typeof name === "string" && name.trim().length > 0);
    if (valid) {
      return { shapeNames: rawNames.slice(), warned: false };
    }
  }
  return { shapeNames: [...VISEME_SHAPES], warned: rawNames !== undefined };
}
function sanitizeConfidence(rawConf) {
  if (typeof rawConf === "number" && Number.isFinite(rawConf)) {
    const clamped = Math.max(0, Math.min(MAX_CONFIDENCE, Math.round(rawConf)));
    const warned = !Number.isInteger(rawConf) || rawConf < 0 || rawConf > MAX_CONFIDENCE;
    return { conf: clamped, warned };
  }
  return { conf: 0, warned: rawConf !== undefined };
}
function sanitizeCueEntry(entry, order, hopMs) {
  if (!Array.isArray(entry) || entry.length < 2) {
    return { cue: null, warnings: 1 };
  }
  const [rawTick, rawKind, rawConf] = entry;
  if (typeof rawTick !== "number" || !Number.isFinite(rawTick) || rawTick < 0) {
    return { cue: null, warnings: 1 };
  }
  if (!Number.isFinite(rawTick * hopMs)) {
    return { cue: null, warnings: 1 };
  }
  const tick = rawTick === 0 ? 0 : rawTick;
  const kind = resolveVisemeIndex(rawKind);
  const { conf, warned: confWarned } = sanitizeConfidence(rawConf);
  let warnings = 0;
  if (!isValidVisemeInput(rawKind)) {
    warnings += 1;
  }
  if (confWarned) {
    warnings += 1;
  }
  return { cue: { tick, kind, conf, order }, warnings };
}
function sortAndMergeCues(entries) {
  let warnings = 0;
  let outOfOrder = false;
  for (let i = 1; i < entries.length; i += 1) {
    if (entries[i].tick < entries[i - 1].tick) {
      outOfOrder = true;
      break;
    }
  }
  if (outOfOrder) {
    warnings += 1;
    entries.sort((a, b) => a.tick - b.tick || a.order - b.order);
  }
  const merged = [];
  for (const item of entries) {
    const prev = merged.length > 0 ? merged[merged.length - 1] : null;
    if (prev && prev[0] === item.tick) {
      merged[merged.length - 1] = [item.tick, item.kind, item.conf];
      warnings += 1;
    } else {
      merged.push([item.tick, item.kind, item.conf]);
    }
  }
  if (merged.length === 0) {
    return { cues: [[0, 0, 0]], warnings: warnings + 1 };
  }
  if (merged[0][0] > 0) {
    merged.unshift([0, 0, 0]);
  }
  return { cues: merged, warnings };
}
export function normalizeClip(raw) {
  if (!raw || typeof raw !== "object" || Array.isArray(raw)) {
    return {
      key: "unknown",
      hop_ms: DEFAULT_HOP_MS,
      shape_names: [...VISEME_SHAPES],
      cues: [[0, 0, 0]],
      warnings: 1
    };
  }
  const { hopMs, warned: hopWarned } = parseHopMs(raw.hop_ms);
  const { shapeNames, warned: namesWarned } = parseShapeNames(raw.shape_names);
  let warnings = 0;
  if (hopWarned) {
    warnings += 1;
  }
  if (namesWarned) {
    warnings += 1;
  }
  const validEntries = [];
  if (Array.isArray(raw.cues)) {
    for (let i = 0; i < raw.cues.length; i += 1) {
      const result = sanitizeCueEntry(raw.cues[i], i, hopMs);
      warnings += result.warnings;
      if (result.cue) {
        validEntries.push(result.cue);
      }
    }
  } else {
    warnings += 1;
  }
  const merged = sortAndMergeCues(validEntries);
  warnings += merged.warnings;
  const key = typeof raw.key === "string" && raw.key.trim().length > 0 ? raw.key : "unknown";
  return {
    ...raw,
    key,
    hop_ms: hopMs,
    shape_names: shapeNames,
    cues: merged.cues,
    warnings
  };
}
export function sampleClip(normalizedClip, ms) {
  if (!normalizedClip || !Array.isArray(normalizedClip.cues) || normalizedClip.cues.length === 0) {
    return [0, 0, 0, 0];
  }
  const { hopMs } = parseHopMs(normalizedClip.hop_ms);
  const safeMs = typeof ms === "number" && Number.isFinite(ms) && ms > 0 ? ms : 0;
  const cues = normalizedClip.cues;
  let lo = 0;
  let hi = cues.length;
  while (lo + 1 < hi) {
    const m = (lo + hi) >> 1;
    if (cues[m][0] * hopMs <= safeMs) {
      lo = m;
    } else {
      hi = m;
    }
  }
  const [tick, kind, conf] = cues[lo];
  const prior = lo > 0 ? resolveVisemeIndex(cues[lo - 1][1]) : 0;
  const target = resolveVisemeIndex(kind);
  const rawT = (safeMs - tick * hopMs) / TRANSITION_MS;
  let clampedT = 0;
  if (Number.isFinite(rawT)) {
    clampedT = Math.max(0, Math.min(1, rawT));
  }
  const smoothT = clampedT * clampedT * (3 - 2 * clampedT);
  const { conf: safeConf } = sanitizeConfidence(conf);
  return [prior, target, smoothT, safeConf];
}
function sample(ms) {
  return sampleClip(clip, ms);
}
function render() {
  if (!clip || !face || !audio) {
    return;
  }
  const rawMs = audio.currentTime * 1000;
  const ms = Number.isFinite(rawMs) && rawMs > 0 ? rawMs : 0;
  const playing = !audio.paused && !audio.ended;
  const [a, b, t, conf] = playing ? sample(ms) : [0, 0, 1, 0];
  const shapeName = clip.shape_names[b] ?? VISEME_SHAPES[0];
  draw(face, a, b, t);
  face.dataset.playing = String(playing);
  face.dataset.shape = shapeName;
  face.dataset.speaking = String(playing && b !== 0);
  face.dataset.audioMs = String(Math.round(ms));
  $("mouth").textContent = shapeName;
  $("time").textContent = Math.round(ms) + " ms";
  $("confidence").textContent = playing ? "置信档 " + conf + "/15" : "静止";
}
function loop() {
  render();
  if (!audio.paused && !audio.ended) {
    raf = requestAnimationFrame(loop);
  } else {
    raf = 0;
  }
}
function resume() {
  cancelAnimationFrame(raf);
  if (document.hidden) {
    render();
    return;
  }
  raf = requestAnimationFrame(loop);
}
async function init() {
  const reply = await fetch("cues");
  if (!reply.ok) {
    throw new Error("未载入已核对的本机声轨和口型；不会使用占位配音。");
  }
  clip = normalizeClip(await reply.json());
  audio.src = "voice";
  audio.load();
  $("start").disabled = false;
  $("pause").disabled = false;
  $("continue").disabled = false;
  if (clip.warnings > 0) {
    $("status").textContent =
      "已载入 " + clip.key + "，已清洗 " + clip.warnings + " 处异常口型数据，按原声音频时钟播放。";
  } else {
    $("status").textContent = "已载入 " + clip.key + "，按原声音频时钟播放。";
  }
  render();
}
function mountPlayer() {
  face = $("face");
  audio = $("voice");
  if (!face || !audio) {
    return;
  }
  $("start").addEventListener("click", () => {
    audio.currentTime = 0;
    audio.play().catch((e) => {
      $("status").textContent = e.message;
    });
  });
  $("pause").addEventListener("click", () => audio.pause());
  $("continue").addEventListener("click", () =>
    audio.play().catch((e) => {
      $("status").textContent = e.message;
    })
  );
  audio.addEventListener("loadedmetadata", () => {
    if (Number.isFinite(audio.duration)) {
      face.dataset.durationMs = String(Math.round(audio.duration * 1000));
      $("seek").disabled = false;
    }
  });
  $("seek").addEventListener("input", () => {
    audio.currentTime = (audio.duration * Number($("seek").value)) / 100;
    resume();
  });
  ["play", "playing", "seeking", "seeked", "timeupdate", "pause", "ended"].forEach((k) =>
    audio.addEventListener(k, resume)
  );
  document.addEventListener("visibilitychange", () => {
    if (document.hidden) {
      cancelAnimationFrame(raf);
    } else {
      resume();
    }
  });
  draw(face, 0, 0, 1);
  init().catch((e) => {
    $("status").textContent = e.message;
  });
}
if (typeof document !== "undefined") {
  mountPlayer();
}
