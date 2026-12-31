// 【模块职责】将原生镜位、焦点和64个字幕中心绘成可无网络浏览的展厅。
// 【上游入口与下游输出】本期自建几何 JSON 输入，2D 画布呈现透视投影。
// 【线程模型与不变量】只在选择或滑杆变化时绘图，不播放闪光或自动镜头晃动。
// 【安全修改指南】近裁面剪切、原始失败帧和字幕真实状态均须保留。
"use strict";
const gallery = JSON.parse(document.querySelector("#frames-json").textContent);
const $ = (id) => document.getElementById(id),
  cv = $("stage"),
  ctx = cv.getContext("2d"),
  W = 960,
  H = 540;
const dot = (a, b) => a.reduce((s, x, i) => s + x * b[i], 0);
const cross = (a, b) => [
  a[1] * b[2] - a[2] * b[1],
  a[2] * b[0] - a[0] * b[2],
  a[0] * b[1] - a[1] * b[0],
];
function normalizeForward(raw) {
  if (
    !Array.isArray(raw) ||
    raw.length < 3 ||
    !Number.isFinite(raw[0]) ||
    !Number.isFinite(raw[1]) ||
    !Number.isFinite(raw[2])
  ) {
    return [0, 0, 1];
  }
  const len = Math.hypot(raw[0], raw[1], raw[2]);
  if (!Number.isFinite(len) || len <= 1e-9) {
    return [0, 0, 1];
  }
  return [raw[0] / len, raw[1] / len, raw[2] / len];
}
function safeEye(raw) {
  if (!Array.isArray(raw) || raw.length < 3) {
    return [0, 0, 0];
  }
  const out = [0, 0, 0];
  for (let i = 0; i < 3; i++) {
    if (Number.isFinite(raw[i])) {
      out[i] = raw[i];
    }
  }
  return out;
}
function buildRightAxis(fwd) {
  const axes = [
    [0, 1, 0],
    [0, 0, 1],
    [1, 0, 0],
  ];
  for (const axis of axes) {
    const raw = cross(axis, fwd);
    const d = Math.hypot(raw[0], raw[1], raw[2]);
    if (d >= 1e-6) {
      return [raw[0] / d, raw[1] / d, raw[2] / d];
    }
  }
  return [1, 0, 0];
}
function normalizeUp(fwd, right) {
  const raw = cross(fwd, right);
  const len = Math.hypot(raw[0], raw[1], raw[2]);
  return [raw[0] / len, raw[1] / len, raw[2] / len];
}
function camera(f) {
  const fwd = normalizeForward(f.forward),
    eye = safeEye(f.eye),
    right = buildRightAxis(fwd),
    up = normalizeUp(fwd, right);
  return (world) => {
    const v = world.map((x, i) => x - eye[i]);
    return [dot(v, right), dot(v, up), dot(v, fwd)];
  };
}
function projection(v, f) {
  const k = W / (2 * Math.tan(f.fov * 0.5));
  return [W * 0.5 + (k * v[0]) / v[2], H * 0.5 - (k * v[1]) / v[2]];
}
function near(points) {
  const p = points.slice(),
    out = [],
    z = 0.04;
  for (let i = 0; i < p.length; i++) {
    const a = p[i],
      b = p[(i + 1) % p.length],
      va = a[2] >= z,
      vb = b[2] >= z;
    if (va) {
      out.push(a);
    }
    if (va !== vb) {
      const t = (z - a[2]) / (b[2] - a[2]);
      out.push(a.map((v, k) => v + t * (b[k] - v)));
    }
  }
  return out;
}
const faces = [
  [0, 2, 3, 1],
  [4, 5, 7, 6],
  [0, 1, 5, 4],
  [2, 6, 7, 3],
  [0, 4, 6, 2],
  [1, 3, 7, 5],
];
function solid(box, cam, f, index) {
  const corners = Array.from({ length: 8 }, (_, i) =>
    cam([0, 1, 2].map((k) => box[2 * k + ((i >> k) & 1)])),
  );
  return faces.flatMap((ids, j) => {
    const pts = near(ids.map((i) => corners[i]));
    if (pts.length < 3) {
      return [];
    }
    return [
      {
        points: pts.map((p) => projection(p, f)),
        depth: pts.reduce((n, p) => n + p[2], 0) / pts.length,
        shade: 22 + ((index * 3 + j) % 7) * 4,
      },
    ];
  });
}
function drawWall(s) {
  ctx.beginPath();
  s.points.forEach(([x, y], i) => {
    if (i === 0) {
      ctx.moveTo(x, y);
    }
    else {
      ctx.lineTo(x, y);
    }
  });
  ctx.closePath();
  ctx.fillStyle = "hsl(199 23% " + s.shade + "%)";
  ctx.fill();
  ctx.strokeStyle = "#53737a";
  ctx.lineWidth = 1;
  ctx.stroke();
}
function badge(p, r, color, text) {
  const x = p[0] * W,
    y = p[1] * H;
  ctx.beginPath();
  ctx.arc(x, y, r, 0, 2 * Math.PI);
  ctx.fillStyle = color;
  ctx.fill();
  ctx.fillStyle = "#061e27";
  ctx.textAlign = "center";
  ctx.font = "bold 15px system-ui";
  ctx.fillText(text, x, y + 5);
}
function captions(h) {
  ctx.textAlign = "center";
  ctx.font = "10px system-ui";
  h.labels.forEach(([x, y, s], i) => {
    ctx.fillStyle = "#0b1c24";
    ctx.fillRect(x - 12.5 * s, y - 6 * s, 25 * s, 12 * s);
    ctx.strokeStyle = "#8dada8";
    ctx.strokeRect(x - 12.5 * s, y - 6 * s, 25 * s, 12 * s);
    ctx.fillStyle = "#ffd18d";
    ctx.fillText(String(i + 1), x, y + 3);
  });
}
function paint() {
  const r = gallery[Number($("room").value)],
    f = r.frames[Number($("frame").value)],
    gradient = ctx.createLinearGradient(0, 0, 0, H);
  gradient.addColorStop(0, "#42657d");
  gradient.addColorStop(1, "#0b2028");
  ctx.fillStyle = gradient;
  ctx.fillRect(0, 0, W, H);
  const display = $("status");
  display.dataset.room = r.id;
  display.dataset.frame = f.i;
  if (f.status !== 1) {
    display.textContent = "此帧没有通过原生镜位检查，保留空画面。";
    return;
  }
  const cam = camera(f);
  r.boxes
    .flatMap((b, i) => solid(b, cam, f, i))
    .sort((a, b) => b.depth - a.depth)
    .forEach(drawWall);
  ctx.strokeStyle = "#8eb7b244";
  ctx.setLineDash([6, 8]);
  ctx.strokeRect(0.16 * W, 0.18 * H, 0.68 * W, 0.64 * H);
  ctx.setLineDash([]);
  badge(f.p, 15, "#87decf", "甲");
  badge(f.s, 13, "#ffca84", "乙");
  if ($("labels").checked && f.hud.code === 1) {
    captions(f.hud);
  }
  display.textContent =
    "帧 " +
    f.i +
    "/143 · 镜臂 " +
    f.arm.toFixed(2) +
    " m · " +
    f.whiskers.length +
    " 束 · 双展品" +
    (f.flags & 8 ? "在" : "不在") +
    "安全框 · " +
    f.hud.quads +
    " 个数字图元";
}
for (const id of ["room", "frame", "labels"]) {
  $(id).addEventListener("input", paint);
}
paint();
