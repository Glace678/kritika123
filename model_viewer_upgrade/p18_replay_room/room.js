// 【模块职责】回放自有 KD2 的匿名轨迹、三种镜头、变速、逐帧及可点击的受击标记。
// 【上下游】本地限定元数据和五秒块；控制时间轴，不改比赛、录像或原客户端。
// 【不变量】未观测数值显示“未记录”；切换镜头不改变源时间，释放旧数据块控制占用。
// 【修改指南】只有有确切来源的事件才画红点；标出采样率，不伪造亚帧命中精度。
import { fresh, pick, paint, chart } from "./plot.js";
const $ = (id) => document.getElementById(id),
  cam = fresh(),
  blocks = new Map();
let meta = null,
  stats = null,
  frames = 0,
  tick = 0,
  playing = false,
  anchor = 0,
  base = 0,
  nonce = 0,
  drag = null,
  chartState = null;
async function get(url) {
  const r = await fetch(url);
  if (!r.ok) {
    throw new Error("没有可读取的本机 KD2；启动工坊时选择录像和摘要。");
  }
  return r.json();
}
function block(i) {
  let request = blocks.get(i);
  if (request) {
    // A scrub back to a live block makes it the newest of the three retained segments.
    blocks.delete(i);
  } else {
    request = get("block/" + i).catch((failure) => {
      // An evicted request may finish after another request for this same block.
      if (blocks.get(i) === request) {
        blocks.delete(i);
      }
      throw failure;
    });
  }
  blocks.set(i, request);
  if (blocks.size > 3) {
    blocks.delete(blocks.keys().next().value);
  }
  return request;
}
function format(ms) {
  return (
    String(Math.floor(ms / 60000)) +
    ":" +
    String(Math.floor(ms / 1000) % 60).padStart(2, "0") +
    "." +
    String(ms % 1000).padStart(3, "0")
  );
}
async function show(n) {
  const gen = ++nonce;
  const fixed = Math.max(0, Math.min(meta.frames - 1, Math.round(n)));
  tick = fixed;
  const span = meta.rate_hz * 5;
  let data;
  try {
    data = await block(Math.floor(fixed / span));
  } catch (failure) {
    if (gen === nonce) {
      throw failure;
    }
    return;
  }
  if (gen !== nonce) {
    return;
  }
  $("status").textContent = "";
  const rows = data[fixed % span],
    mode = $("mode").value,
    selected = Number($("track").value);
  const who = mode === "auto" ? pick(stats, fixed, meta.rate_hz, selected) : selected;
  paint($("arena"), rows, mode, cam, who, fixed);
  showChart(who);
  const t = rows[who],
    name = (v) => (v === meta.unknown ? "未记录" : String(v));
  $("metrics").textContent =
    "HP " + name(t[5]) + " / MP " + name(t[6]) + " / 韧性 " + name(t[7]) + " / 技能 " + name(t[4]);
  $("clock").textContent = format(Math.round((fixed * 1000) / meta.rate_hz));
  $("seek").value = fixed;
  $("arena").dataset.frame = String(fixed);
  $("arena").dataset.mode = mode;
  $("arena").dataset.focus = String(who);
}
function showChart(who) {
  const canvas = $("chart");
  if (chartState && chartState.who === who &&
      chartState.width === canvas.width && chartState.height === canvas.height) {
    return;
  }
  chart(canvas, stats, who);
  chartState = { who, width: canvas.width, height: canvas.height };
}
function pause() {
  playing = false;
  cancelAnimationFrame(frames);
  $("play").textContent = "播放";
}
function seek(n) {
  pause();
  show(n).catch(error);
}
function error(e) {
  pause();
  $("status").textContent = e.message;
}
function loop(now) {
  if (!playing) {
    return;
  }
  const n = base + ((now - anchor) * meta.rate_hz * Number($("speed").value)) / 1000;
  show(n).catch(error);
  if (n >= meta.frames - 1) {
    pause();
    return;
  }
  frames = requestAnimationFrame(loop);
}
function start() {
  if (!meta) {
    return;
  }
  if (playing) {
    pause();
    return;
  }
  playing = true;
  anchor = performance.now();
  base = tick >= meta.frames - 1 ? 0 : tick;
  $("play").textContent = "暂停";
  frames = requestAnimationFrame(loop);
}
function markers() {
  $("marks").replaceChildren();
  for (const m of stats.damage_markers.filter((x) => x.received > 0).slice(0, 30)) {
    const b = document.createElement("button");
    b.textContent =
      "● " + format(Math.round((1000 * m.tick) / meta.rate_hz)) + " T" + (m.track + 1);
    b.title = "观测承伤 " + m.received + "；回看此前三秒";
    b.dataset.rewind = String(Math.max(0, m.tick - 3 * meta.rate_hz));
    b.addEventListener("click", () => seek(Number(b.dataset.rewind)));
    $("marks").append(b);
  }
  if (!$("marks").children.length) {
    $("marks").textContent = "没有记录到承伤事件。";
  }
}
function move(key) {
  const d = 0.18,
    c = Math.cos(cam.yaw),
    s = Math.sin(cam.yaw);
  const actions = {
    w: () => {
      cam.x += s * d;
      cam.z += c * d;
    },
    s: () => {
      cam.x -= s * d;
      cam.z -= c * d;
    },
    a: () => {
      cam.x -= c * d;
      cam.z += s * d;
    },
    d: () => {
      cam.x += c * d;
      cam.z -= s * d;
    },
    q: () => {
      cam.y -= d;
    },
    e: () => {
      cam.y += d;
    },
    z: () => {
      cam.roll -= 0.04;
    },
    x: () => {
      cam.roll += 0.04;
    }
  };
  if (actions[key]) {
    actions[key]();
    show(tick).catch(error);
  }
}
function finishDrag(pointerId) {
  if (!drag || drag.id !== pointerId) {
    return;
  }
  drag = null;
  const arena = $("arena");
  if (arena.hasPointerCapture(pointerId)) {
    arena.releasePointerCapture(pointerId);
  }
}
function controls() {
  $("play").onclick = start;
  $("back").onclick = () => seek(tick - 1);
  $("next").onclick = () => seek(tick + 1);
  $("seek").oninput = () => seek(Number($("seek").value));
  $("speed").onchange = () => {
    base = tick;
    anchor = performance.now();
  };
  $("mode").onchange = () => {
    if (drag) {
      finishDrag(drag.id);
    }
    show(tick).catch(error);
  };
  $("track").onchange = () => show(tick).catch(error);
  cameraControls();
}
function cameraControls() {
  const a = $("arena");
  a.onkeydown = (e) => {
    if ($("mode").value === "free") {
      move(e.key.toLowerCase());
    }
  };
  a.onpointerdown = (e) => {
    if ($("mode").value !== "free" || drag || e.button !== 0) {
      return;
    }
    a.setPointerCapture(e.pointerId);
    drag = { id: e.pointerId, x: e.clientX, y: e.clientY };
  };
  a.onpointermove = (e) => {
    if (!drag || e.pointerId !== drag.id) {
      return;
    }
    cam.yaw += (e.clientX - drag.x) * 0.008;
    cam.pitch = Math.max(-1.3, Math.min(1.3, cam.pitch - (e.clientY - drag.y) * 0.008));
    drag.x = e.clientX;
    drag.y = e.clientY;
    show(tick).catch(error);
  };
  a.onpointerup = a.onpointercancel = a.onlostpointercapture = (e) => finishDrag(e.pointerId);
  window.addEventListener("blur", () => {
    if (drag) {
      finishDrag(drag.id);
    }
  });
}
async function init() {
  [meta, stats] = await Promise.all([get("meta"), get("timeline")]);
  $("metadata").textContent =
    meta.source +
    " · " +
    meta.tracks +
    " 条匿名轨迹 · " +
    meta.rate_hz +
    " Hz · " +
    meta.chunks +
    " 个独立段";
  for (let i = 0; i < meta.tracks; i++) {
    const o = document.createElement("option");
    o.value = i;
    o.textContent = "T" + (i + 1);
    $("track").append(o);
  }
  $("seek").max = meta.frames - 1;
  for (const id of ["play", "back", "next", "seek"]) {
    $(id).disabled = false;
  }
  controls();
  markers();
  await show(0);
}
init().catch(error);
