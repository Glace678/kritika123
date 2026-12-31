// 【模块职责】渲染本机自有双孔展板剖面，并协同 GPU 贴图预算账本完成切图与离页显存释放。
// 【上游入口与下游输出】由 p18_prop_room/index.html 以 ES 模块加载，请求 /zenith/prop-section/view/* 并更新画布与状态栏。
// 【线程模型与不变量】主线程按 serial 串行提交；每次切换剖面、失败回退或 pagehide/beforeunload 均先释放旧贴图句柄再更新视图。
// 【验证方法】运行 node model_viewer_upgrade/p18_prop_room/test_l182_texture_budget.mjs 与无头 Chromium 页面冒烟。
import { TextureBudgetLedger } from "./texture_budget.js";

const el = (id) => document.getElementById(id);
const view = el("view"),
  g = view.getContext("2d");
const textureLedger = new TextureBudgetLedger();
textureLedger.bindLifecycleRelease(window);
let mesh = null,
  serial = 0,
  drag = null;

function extractPayloadTextures(payload) {
  if (!payload || typeof payload !== "object") {
    return [];
  }
  const found = [];
  if (Array.isArray(payload.textures)) {
    found.push(...payload.textures);
  }
  if (Array.isArray(payload.pieces)) {
    for (const piece of payload.pieces) {
      if (piece?.texture) {
        found.push(piece.texture);
      }
      if (Array.isArray(piece?.textures)) {
        found.push(...piece.textures);
      }
    }
  }
  return found;
}

function updateBudgetReadout() {
  const node = el("texture-budget");
  if (!node) {
    return;
  }
  node.textContent = textureLedger.formatSummary();
  if (textureLedger.rejectedCount > 0) {
    node.dataset.state = "error";
  } else if (textureLedger.downsampledCount > 0) {
    node.dataset.state = "warn";
  } else {
    node.dataset.state = "ok";
  }
}
function project(p, n) {
  const x = p[0],
    y = p[1],
    z = p[2] + n;
  return [
    440 + (x * 0.92 - y * 0.46) * 63,
    218 - (z * 0.86 + y * 0.69 + x * 0.29) * 63,
    x * 0.4 + y * 0.77 + z * 0.46,
  ];
}
function surface(shape, index, total) {
  const offset = (index - (total - 1) / 2) * 1.45;
  const pts = shape.positions.map((p) => project(p, offset));
  const remembered = new Map(
    shape.old_caps.map(([i, layer, uv]) => [i, { layer, uv }]),
  );
  return shape.triangles.map((ids, i) => {
    const v = ids.map((id) => pts[id]);
    const current = i >= shape.cap_begin;
    const prior = remembered.get(i);
    const cap = current || !!prior;
    const corner = current
      ? shape.cap_corner_uv.slice(
          6 * (i - shape.cap_begin),
          6 * (i - shape.cap_begin) + 6,
        )
      : (prior?.uv ?? []);
    return { v, cap, corner, depth: (v[0][2] + v[1][2] + v[2][2]) / 3 };
  });
}
function tint(t, uv) {
  const a = Math.exp(-t / 1.3),
    s = uv.length ? 0.8 + 0.2 * Math.cos(11 * (uv[0] + uv[1])) : 1;
  return (
    "rgb(" +
    Math.round((94 + 149 * a) * s) +
    "," +
    Math.round((56 + 114 * a) * s) +
    "," +
    Math.round((43 + 43 * a) * s) +
    ")"
  );
}
function paint() {
  if (!mesh) {
    return;
  }
  const t = Number(el("cool").value);
  el("cool-read").value = t.toFixed(1) + " s";
  g.fillStyle = "#172838";
  g.fillRect(0, 0, view.width, view.height);
  g.font = "12px system-ui";
  g.fillStyle = "#a0b9c8";
  g.fillText("SECTION / CLOSED SOLIDS", 18, 28);
  const faces = mesh.pieces
    .flatMap((p, i) => surface(p, i, mesh.pieces.length))
    .sort((a, b) => a.depth - b.depth);
  for (const { v, cap, corner } of faces) {
    g.beginPath();
    g.moveTo(v[0][0], v[0][1]);
    g.lineTo(v[1][0], v[1][1]);
    g.lineTo(v[2][0], v[2][1]);
    g.closePath();
    const sy = v[1][1] - v[0][1],
      sx = v[1][0] - v[0][0];
    const facing = sx * (v[2][1] - v[0][1]) - sy * (v[2][0] - v[0][0]) < 0;
    const surfaceColor = facing ? "#548397" : "#345868";
    g.fillStyle = cap ? tint(t, corner) : surfaceColor;
    g.fill();
    g.strokeStyle = cap ? "#8d674a" : "#355b69";
    g.lineWidth = 0.5;
    g.stroke();
  }
}
async function load() {
  const request = ++serial,
    a = Number(el("angle").value),
    d = Number(el("depth").value);
  el("angle-read").value = a + "°";
  try {
    const r = await fetch("view/" + a + "/" + d);
    if (!r.ok) {
      throw Error();
    }
    const next = await r.json();
    if (request !== serial) {
      return;
    }
    const budgetReport = textureLedger.loadBatch(extractPayloadTextures(next));
    mesh = next;
    paint();
    updateBudgetReadout();
    const first = next.steps[0],
      last = next.steps.at(-1);
    const total = next.pieces.reduce((x, p) => x + p.volume, 0);
    const budgetAlert = budgetReport.warnings.length
      ? "｜贴图预算告警：" + budgetReport.warnings.join("；")
      : "";
    el("status").textContent =
      next.pieces.length +
      " 个封闭实体｜首层 " +
      first.loops +
      " 条环、" +
      first.holes +
      " 个孔｜总体积 " +
      total.toFixed(4) +
      "｜最近一次原生网格耗时 " +
      (last.native_ns / 1e6).toFixed(3) +
      " ms" +
      budgetAlert;
  } catch {
    if (request === serial) {
      textureLedger.releaseAll();
      updateBudgetReadout();
      mesh = null;
      g.clearRect(0, 0, view.width, view.height);
      el("status").textContent = "此剖面不可用或未启用；未显示旧结果。";
    }
  }
}
el("angle").onchange = load;
el("depth").onchange = load;
el("cool").oninput = paint;
view.onpointerdown = (e) => {
  drag = { x: e.clientX, a: Number(el("angle").value) };
  view.setPointerCapture(e.pointerId);
};
view.onpointerup = (e) => {
  if (!drag) {
    return;
  }
  el("angle").value = Math.round(
    Math.max(-35, Math.min(35, drag.a + (e.clientX - drag.x) / 4)),
  );
  drag = null;
  load();
};
view.onpointercancel = () => {
  drag = null;
};
updateBudgetReadout();
load();
