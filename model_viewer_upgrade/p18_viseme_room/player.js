// 【模块职责】以 HTMLAudioElement 的 currentTime 而非累加的浏览器帧时钟采样嘴形。
// 【上下游】同源恢复的固定 clip 时间轴、原声播放/寻位；更新可见姿态、时间和置信度。
// 【不变量】暂停、结束、后台不积累动画时间；错误文件不在初始化时替换声音。
// 【修改指南】10 ms 分格只定义采样率，不代表识别每种语言每个辅音的真实准确率。
import { draw } from "./face.js";
const $ = (id) => document.getElementById(id),
  face = $("face"),
  audio = $("voice");
let clip = null,
  raf = 0;
function sample(ms) {
  let lo = 0,
    hi = clip.cues.length;
  while (lo + 1 < hi) {
    const m = (lo + hi) >> 1;
    if (clip.cues[m][0] * 10 <= ms) {
      lo = m;
    } else {
      hi = m;
    }
  }
  const [tick, kind, conf] = clip.cues[lo],
    prior = lo > 0 ? clip.cues[lo - 1][1] : 0;
  let t = Math.max(0, Math.min(1, (ms - tick * 10) / 35));
  t = t * t * (3 - 2 * t);
  return [prior, kind, t, conf];
}
function render() {
  if (!clip) {
    return;
  }
  const ms = audio.currentTime * 1000,
    playing = !audio.paused && !audio.ended;
  const [a, b, t, conf] = playing ? sample(ms) : [0, 0, 1, 0];
  draw(face, a, b, t);
  face.dataset.playing = String(playing);
  face.dataset.shape = clip.shape_names[b];
  face.dataset.speaking = String(playing && b !== 0);
  face.dataset.audioMs = String(Math.round(ms));
  $("mouth").textContent = clip.shape_names[b];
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
  clip = await reply.json();
  audio.src = "voice";
  audio.load();
  $("start").disabled = false;
  $("pause").disabled = false;
  $("continue").disabled = false;
  $("status").textContent = "已载入 " + clip.key + "，按原声音频时钟播放。";
  render();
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
