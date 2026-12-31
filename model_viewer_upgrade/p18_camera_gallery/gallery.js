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
  H = 540,
  NEAR_Z = 0.04,
  FAR_Z = 1000,
  FOV_MIN = 0.35,
  FOV_MAX = 2.5,
  CLIP_EPS = 1e-12,
  CANVAS_LIMIT = 1e6;
const dot = (a, b) => a.reduce((s, x, i) => s + x * b[i], 0);
const cross = (a, b) => [
  a[1] * b[2] - a[2] * b[1],
  a[2] * b[0] - a[0] * b[2],
  a[0] * b[1] - a[1] * b[0],
];
function isFiniteVec3(p) {
  return (
    Array.isArray(p) &&
    p.length >= 3 &&
    Number.isFinite(p[0]) &&
    Number.isFinite(p[1]) &&
    Number.isFinite(p[2])
  );
}
function isFinitePoint2(pt) {
  return (
    Array.isArray(pt) &&
    pt.length >= 2 &&
    Number.isFinite(pt[0]) &&
    Number.isFinite(pt[1]) &&
    Math.abs(pt[0]) <= CANVAS_LIMIT &&
    Math.abs(pt[1]) <= CANVAS_LIMIT
  );
}
function sanitizeFov(fov) {
  if (typeof fov !== "number" || !Number.isFinite(fov) || fov <= 0 || fov >= Math.PI) {
    return null;
  }
  return Math.min(FOV_MAX, Math.max(FOV_MIN, fov));
}
function camera(f) {
  const raw = cross([0, 1, 0], f.forward),
    d = Math.hypot(...raw),
    right = raw.map((x) => x / d),
    up = cross(f.forward, right);
  return (world) => {
    const v = world.map((x, i) => x - f.eye[i]);
    return [dot(v, right), dot(v, up), dot(v, f.forward)];
  };
}
function projection(v, f) {
  if (!isFiniteVec3(v) || v[2] < NEAR_Z || v[2] > FAR_Z) {
    return null;
  }
  const fov = f && typeof f === "object" ? sanitizeFov(f.fov) : null;
  if (fov === null) {
    return null;
  }
  const halfTan = Math.tan(fov * 0.5);
  if (!Number.isFinite(halfTan) || halfTan <= 0) {
    return null;
  }
  const k = W / (2 * halfTan);
  const pt = [W * 0.5 + (k * v[0]) / v[2], H * 0.5 - (k * v[1]) / v[2]];
  return isFinitePoint2(pt) ? pt : null;
}
function intersectZ(a, b, planeZ) {
  const dz = b[2] - a[2];
  if (Math.abs(dz) < CLIP_EPS) {
    return null;
  }
  const t = (planeZ - a[2]) / dz;
  const pt = [a[0] + t * (b[0] - a[0]), a[1] + t * (b[1] - a[1]), planeZ];
  return isFiniteVec3(pt) ? pt : null;
}
function clipPlaneZ(points, planeZ, keepGreater) {
  const out = [];
  for (let i = 0; i < points.length; i++) {
    const a = points[i],
      b = points[(i + 1) % points.length],
      va = keepGreater ? a[2] >= planeZ : a[2] <= planeZ,
      vb = keepGreater ? b[2] >= planeZ : b[2] <= planeZ;
    if (va) {
      out.push(a);
    }
    if (va !== vb) {
      const hit = intersectZ(a, b, planeZ);
      if (hit) {
        out.push(hit);
      }
    }
  }
  return out;
}
function clipZ(points, nearZ = NEAR_Z, farZ = FAR_Z) {
  if (
    !Array.isArray(points) ||
    points.length < 3 ||
    !Number.isFinite(nearZ) ||
    !Number.isFinite(farZ) ||
    nearZ <= 0 ||
    nearZ >= farZ
  ) {
    return [];
  }
  for (let i = 0; i < points.length; i++) {
    if (!isFiniteVec3(points[i])) {
      return [];
    }
  }
  const nearClipped = clipPlaneZ(points, nearZ, true);
  if (nearClipped.length < 3) {
    return [];
  }
  const bothClipped = clipPlaneZ(nearClipped, farZ, false);
  return bothClipped.length >= 3 ? bothClipped : [];
}
function near(points) {
  return clipZ(points, NEAR_Z, FAR_Z);
}
const faces = [
  [0, 2, 3, 1],
  [4, 5, 7, 6],
  [0, 1, 5, 4],
  [2, 6, 7, 3],
  [0, 4, 6, 2],
  [1, 3, 7, 5],
];
function isValidBox(box) {
  if (!Array.isArray(box) || box.length !== 6) {
    return false;
  }
  for (let i = 0; i < 6; i++) {
    if (!Number.isFinite(box[i])) {
      return false;
    }
  }
  return box[0] < box[1] && box[2] < box[3] && box[4] < box[5];
}
function solid(box, cam, f, index) {
  if (!isValidBox(box) || typeof cam !== "function" || !f || typeof f !== "object") {
    return [];
  }
  if (sanitizeFov(f.fov) === null) {
    return [];
  }
  const corners = Array.from({ length: 8 }, (_, i) =>
    cam([0, 1, 2].map((k) => box[2 * k + ((i >> k) & 1)])),
  );
  return faces.flatMap((ids, j) => {
    const pts = clipZ(ids.map((i) => corners[i]), NEAR_Z, FAR_Z);
    if (pts.length < 3) {
      return [];
    }
    const projected = [];
    let depthSum = 0;
    for (let k = 0; k < pts.length; k++) {
      const p2 = projection(pts[k], f);
      if (p2 === null) {
        return [];
      }
      projected.push(p2);
      depthSum += pts[k][2];
    }
    const depth = depthSum / pts.length;
    if (!Number.isFinite(depth)) {
      return [];
    }
    return [
      {
        points: projected,
        depth,
        shade: 22 + ((index * 3 + j) % 7) * 4,
      },
    ];
  });
}
function drawWall(s) {
  if (!s || !Array.isArray(s.points) || s.points.length < 3) {
    return;
  }
  for (let i = 0; i < s.points.length; i++) {
    if (!isFinitePoint2(s.points[i])) {
      return;
    }
  }
  ctx.beginPath();
  s.points.forEach(([x, y], i) => {
    if (i === 0) {
      ctx.moveTo(x, y);
    } else {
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
