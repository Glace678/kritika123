// 【模块职责】呈现工坊同一真实音频、几何报告和后端计算的触觉时间轴，并统一管理声学房音频生命周期与混响尾音回收。
// 【上下游】只取本机已选静态场景；普通音频控件、常驻 AudioContext 与可选手柄标准双马达出口。
// 【不变量】零强度、停止、切换、失焦与卸载都复位马达并归零 rAF 与音频节点；不声称系统调度等于物理反馈。
// 【修改指南】不要扩为系统 HID 或读取设备标识；动态音频节点须经 trackNode() 注册，运行 `node --test tests/test_l179_audio_lifecycle.mjs` 验证。
const el = (k) => document.getElementById(k);
const audio = el("audio"),
  plot = el("plot"),
  select = el("scene");
let record = null,
  version = 0,
  last = -1,
  raf = 0,
  activeActuator = null,
  activeFetchController = null,
  audioCtx = null,
  tailMonitorTimer = 0,
  tailQuietSince = 0,
  tailStartedAt = 0;

const TAIL_SILENCE_DBFS = -90;
const TAIL_SILENCE_LINEAR = Math.pow(10, TAIL_SILENCE_DBFS / 20);
const TAIL_HOLD_MS = 250;
const TAIL_MAX_MS = 8000;
const TAIL_POLL_MS = 50;
const trackedNodes = new Set();

function resetMotor() {
  if (activeActuator?.reset) {
    activeActuator.reset().catch(() => {
      el("device").textContent = "设备未接受复位。";
    });
  }
  activeActuator = null;
  last = -1;
}
function cancelFrameLoop() {
  if (raf !== 0) {
    cancelAnimationFrame(raf);
    raf = 0;
  }
}
function abortPendingFetch() {
  if (activeFetchController) {
    activeFetchController.abort();
    activeFetchController = null;
  }
}
function ensureAudioContext() {
  if (audioCtx && audioCtx.state !== "closed") {
    return audioCtx;
  }
  const AudioCtx =
    globalThis.AudioContext || globalThis.webkitAudioContext || null;
  if (typeof AudioCtx !== "function") {
    return null;
  }
  audioCtx = new AudioCtx();
  return audioCtx;
}
function clearTailMonitor() {
  if (tailMonitorTimer !== 0) {
    clearInterval(tailMonitorTimer);
    tailMonitorTimer = 0;
  }
  tailQuietSince = 0;
  tailStartedAt = 0;
}
function releaseNode(entry) {
  if (!entry || !trackedNodes.has(entry)) {
    return;
  }
  trackedNodes.delete(entry);
  const { node, kind } = entry;
  if (!node) {
    return;
  }
  if ("onended" in node) {
    node.onended = null;
  }
  if (kind === "source" && typeof node.stop === "function") {
    try {
      node.stop(0);
    } catch (err) {
      // Source node may already be stopped or not yet started.
      void err;
    }
  }
  if (typeof node.disconnect === "function") {
    try {
      node.disconnect();
    } catch (err) {
      // AudioNode may already be disconnected.
      void err;
    }
  }
  if (kind === "convolver") {
    node.buffer = null;
  }
}
function trackNode(node, kind = "node") {
  if (!node) {
    return null;
  }
  const entry = { node, kind };
  trackedNodes.add(entry);
  if (kind === "source") {
    const prevOnEnded =
      typeof node.onended === "function" ? node.onended : null;
    node.onended = (...args) => {
      node.onended = null;
      releaseNode(entry);
      if (prevOnEnded) {
        prevOnEnded.apply(node, args);
      }
    };
  }
  return entry;
}
function reclaimAudioGraph() {
  clearTailMonitor();
  for (const entry of Array.from(trackedNodes)) {
    releaseNode(entry);
  }
}
function computeBufferRms(samples) {
  if (!samples || samples.length === 0) {
    return 0;
  }
  let sumSq = 0;
  for (let i = 0; i < samples.length; i++) {
    const s = samples[i];
    const finite = Number.isFinite(s) ? s : 0;
    sumSq += finite * finite;
  }
  return Math.sqrt(sumSq / samples.length);
}
function findTrackedAnalyser() {
  for (const entry of trackedNodes) {
    if (
      entry.kind === "analyser" &&
      entry.node &&
      typeof entry.node.getFloatTimeDomainData === "function"
    ) {
      return entry.node;
    }
  }
  return null;
}
function startTailDecayMonitor(analyser) {
  clearTailMonitor();
  if (!analyser || typeof analyser.getFloatTimeDomainData !== "function") {
    reclaimAudioGraph();
    return;
  }
  const size =
    Number.isInteger(analyser.fftSize) && analyser.fftSize > 0
      ? analyser.fftSize
      : 256;
  const buf = new Float32Array(size);
  tailStartedAt = Date.now();
  tailQuietSince = 0;
  tailMonitorTimer = setInterval(() => {
    if (trackedNodes.size === 0) {
      clearTailMonitor();
      return;
    }
    const now = Date.now();
    if (now - tailStartedAt >= TAIL_MAX_MS) {
      reclaimAudioGraph();
      return;
    }
    analyser.getFloatTimeDomainData(buf);
    const rms = computeBufferRms(buf);
    if (rms <= TAIL_SILENCE_LINEAR) {
      if (tailQuietSince === 0) {
        tailQuietSince = now;
      } else if (now - tailQuietSince >= TAIL_HOLD_MS) {
        reclaimAudioGraph();
      }
    } else {
      tailQuietSince = 0;
    }
  }, TAIL_POLL_MS);
}
function stop() {
  cancelFrameLoop();
  reclaimAudioGraph();
  audio.pause();
  audio.currentTime = 0;
  resetMotor();
}
function clearMediaAndCanvasState() {
  record = null;
  if (typeof audio.removeAttribute === "function") {
    audio.removeAttribute("src");
    if (audio.src) {
      audio.src = "";
    }
  } else {
    audio.src = "";
  }
  if (typeof audio.load === "function") {
    audio.load();
  }
  plot.dataset.case = "";
  plot.dataset.playing = "no";
  plot.dataset.seconds = "0.000";
  plot.dataset.hapticFrames = "0";
  draw(0);
  el("play").disabled = true;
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
  raf = 0;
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
  } else {
    raf = 0;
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
function renderLoadedRecord(key, r) {
  record = r;
  const g = r.geometry;
  el("geometry").textContent =
    "阻挡 " +
    g.blocked +
    "/" +
    g.rays +
    " 条探测线 · 直达 " +
    g.distance.toFixed(2) +
    " 米 · 绕行 " +
    (g.detour ? g.detour.toFixed(2) + " 米" : "无") +
    " · 早反射 " +
    (g.echo_path ? g.echo_path.toFixed(2) + " 米" : "无");
  audio.src = key + ".wav";
  audio.load();
  draw(0);
  el("play").disabled = false;
  el("status").textContent =
    "48 kHz 立体声 · " + r.haptics.length + " 个频谱时刻 · 本机自制音源";
  plot.dataset.case = key;
  plot.dataset.hapticFrames = String(r.haptics.length);
}
async function choose() {
  abortPendingFetch();
  stop();
  record = null;
  const n = ++version;
  el("play").disabled = true;
  const key = select.value;
  const controller =
    typeof AbortController === "function" ? new AbortController() : null;
  activeFetchController = controller;
  try {
    const fetchOpts = controller ? { signal: controller.signal } : undefined;
    const res = await fetch(key + ".json", fetchOpts);
    if (!res.ok) {
      throw new Error("请用 --p18-acoustics 指定本机已核对的声学库。");
    }
    const r = await res.json();
    if (n !== version || controller?.signal?.aborted) {
      return;
    }
    if (activeFetchController === controller) {
      activeFetchController = null;
    }
    renderLoadedRecord(key, r);
  } catch (e) {
    if (activeFetchController === controller) {
      activeFetchController = null;
    }
    if (
      n !== version ||
      e?.name === "AbortError" ||
      controller?.signal?.aborted
    ) {
      return;
    }
    clearMediaAndCanvasState();
    el("status").textContent = e?.message || String(e);
  }
}
function settleTailOrReclaim() {
  const analyser = findTrackedAnalyser();
  if (analyser) {
    startTailDecayMonitor(analyser);
    return;
  }
  if (trackedNodes.size > 0) {
    reclaimAudioGraph();
  }
}
function handlePlaybackPause() {
  cancelFrameLoop();
  resetMotor();
  settleTailOrReclaim();
}
function handlePlaybackEnded() {
  cancelFrameLoop();
  resetMotor();
  settleTailOrReclaim();
}
function teardownOnPageHide() {
  abortPendingFetch();
  stop();
  reclaimAudioGraph();
  const ctxToClose = audioCtx;
  audioCtx = null;
  if (ctxToClose && ctxToClose.state !== "closed" && typeof ctxToClose.close === "function") {
    Promise.resolve(ctxToClose.close()).catch(() => undefined);
  }
}
el("strength").oninput = () => {
  el("pct").textContent = el("strength").value + "%";
  if (Number(el("strength").value) === 0) {
    resetMotor();
  }
};
el("play").onclick = () => {
  const ctx = ensureAudioContext();
  if (ctx && ctx.state === "suspended" && typeof ctx.resume === "function") {
    Promise.resolve(ctx.resume()).catch(() => undefined);
  }
  audio.currentTime = 0;
  audio.play().catch((e) => {
    el("status").textContent = e.message;
  });
};
el("stop").onclick = stop;
select.onchange = choose;
audio.onplay = () => {
  cancelFrameLoop();
  frame();
};
audio.onpause = handlePlaybackPause;
audio.onended = handlePlaybackEnded;
window.addEventListener("blur", resetMotor);
window.addEventListener("pagehide", teardownOnPageHide);
document.addEventListener("visibilitychange", () => {
  if (document.hidden) {
    stop();
  }
});
globalThis.__P18_ACOUSTIC_LIFECYCLE__ = Object.freeze({
  TAIL_SILENCE_DBFS,
  TAIL_SILENCE_LINEAR,
  TAIL_HOLD_MS,
  TAIL_MAX_MS,
  TAIL_POLL_MS,
  ensureAudioContext,
  trackNode,
  startTailDecayMonitor,
  reclaimAudioGraph,
  getSnapshot() {
    return {
      raf,
      version,
      hasRecord: record !== null,
      hasActiveFetch: activeFetchController !== null,
      trackedNodeCount: trackedNodes.size,
      hasTailMonitor: Boolean(tailMonitorTimer),
      audioContextState: audioCtx ? audioCtx.state : null,
    };
  },
});
choose();
