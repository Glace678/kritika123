// 【模块职责】将原生镜位、焦点和64个字幕中心绘成可无网络浏览的展厅，并提供零依赖 JSON 安全校验。
// 【上游入口与下游输出】本期自建几何 JSON 输入，经白名单校验后由 2D 画布呈现透视投影。
// 【线程模型与不变量】只在选择或滑杆变化时绘图，不播放闪光或自动镜头晃动；异常载荷安全降级。
// 【安全修改指南】近裁面剪切、原始失败帧和字幕真实状态均须保留；运行 test_l180_json_security.mjs 验证。
"use strict";
const LIMITS = {
  bytes: 16 * 1024 * 1024,
  depth: 16,
  rooms: 16,
  boxes: 4096,
  frames: 4096,
  whiskers: 256,
  labels: 512,
};
const FORBIDDEN_KEYS = new Set(["__proto__", "prototype", "constructor"]);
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
const isPlainObject = (v) => v !== null && typeof v === "object" && !Array.isArray(v);
const isNonNegInt = (v) => typeof v === "number" && Number.isSafeInteger(v) && v >= 0;
const isFiniteNum = (v) => typeof v === "number" && Number.isFinite(v);
const hasForbiddenOwnKey = (obj) => Object.keys(obj).some((k) => FORBIDDEN_KEYS.has(k));

function copyFiniteNums(arr, minLen, maxLen) {
  if (!Array.isArray(arr) || arr.length < minLen || arr.length > maxLen) {
    return null;
  }
  const out = new Array(arr.length);
  for (let i = 0; i < arr.length; i++) {
    if (!isFiniteNum(arr[i])) {
      return null;
    }
    out[i] = arr[i];
  }
  return out;
}
function checkJsonDepth(text, maxDepth) {
  let depth = 0,
    inString = false,
    escaped = false;
  for (let i = 0; i < text.length; i++) {
    const ch = text[i];
    if (inString) {
      if (escaped) {
        escaped = false;
      } else if (ch === "\\") {
        escaped = true;
      } else if (ch === '"') {
        inString = false;
      }
      continue;
    }
    if (ch === '"') {
      inString = true;
      continue;
    }
    if (ch === "{" || ch === "[") {
      depth += 1;
      if (depth > maxDepth) {
        return false;
      }
    } else if (ch === "}" || ch === "]") {
      depth -= 1;
    }
  }
  return true;
}
function parseSafeJson(rawText) {
  if (typeof rawText !== "string" || !rawText.trim()) {
    return { ok: false, reason: "未找到有效的镜头画廊数据。" };
  }
  if (rawText.length > LIMITS.bytes) {
    return { ok: false, reason: "镜头数据超出大小上限，已拒绝加载。" };
  }
  if (!checkJsonDepth(rawText, LIMITS.depth)) {
    return { ok: false, reason: "镜头数据嵌套层级过深，已拒绝加载。" };
  }
  let polluted = false;
  let parsed;
  try {
    parsed = JSON.parse(rawText, (key, value) => {
      if (FORBIDDEN_KEYS.has(key)) {
        polluted = true;
        return undefined;
      }
      return value;
    });
  } catch (_err) {
    return { ok: false, reason: "镜头数据 JSON 格式错误，已拒绝加载。" };
  }
  if (polluted) {
    return { ok: false, reason: "检测到非法原型污染键，已拒绝加载。" };
  }
  return { ok: true, value: parsed };
}
function mapStrict(arr, minLen, maxLen, mapper) {
  if (!Array.isArray(arr) || arr.length < minLen || arr.length > maxLen) {
    return null;
  }
  const out = new Array(arr.length);
  for (let i = 0; i < arr.length; i++) {
    const item = mapper(arr[i]);
    if (item === null) {
      return null;
    }
    out[i] = item;
  }
  return out;
}
function validateHud(raw) {
  if (!isPlainObject(raw) || hasForbiddenOwnKey(raw)) {
    return null;
  }
  if (!Number.isSafeInteger(raw.code) || !isNonNegInt(raw.quads)) {
    return null;
  }
  const labels = mapStrict(raw.labels, 0, LIMITS.labels, (v) => copyFiniteNums(v, 3, 3));
  if (!labels) {
    return null;
  }
  const hud = Object.create(null);
  hud.code = raw.code;
  hud.quads = raw.quads;
  hud.labels = labels;
  return hud;
}
function validateFrame(raw) {
  if (!isPlainObject(raw) || hasForbiddenOwnKey(raw)) {
    return null;
  }
  if (!isNonNegInt(raw.i) || !Number.isSafeInteger(raw.status)) {
    return null;
  }
  const frame = Object.create(null);
  frame.i = raw.i;
  frame.status = raw.status;
  if (raw.status !== 1) {
    return frame;
  }
  const eye = copyFiniteNums(raw.eye, 3, 3);
  const forward = copyFiniteNums(raw.forward, 3, 3);
  const p = copyFiniteNums(raw.p, 2, 2);
  const s = copyFiniteNums(raw.s, 2, 2);
  const whiskers = copyFiniteNums(raw.whiskers, 0, LIMITS.whiskers);
  const hud = validateHud(raw.hud);
  const fovValid = isFiniteNum(raw.fov) && raw.fov > 0 && raw.fov < Math.PI;
  const forwardSpan = forward ? Math.hypot(...cross([0, 1, 0], forward)) : 0;
  if (
    !eye ||
    !forward ||
    forwardSpan <= 1e-9 ||
    !p ||
    !s ||
    !fovValid ||
    !isFiniteNum(raw.arm) ||
    !Number.isSafeInteger(raw.flags) ||
    !whiskers ||
    !hud
  ) {
    return null;
  }
  frame.eye = eye;
  frame.forward = forward;
  frame.p = p;
  frame.s = s;
  frame.fov = raw.fov;
  frame.arm = raw.arm;
  frame.flags = raw.flags;
  frame.whiskers = whiskers;
  frame.hud = hud;
  return frame;
}
function validateRoom(raw) {
  if (!isPlainObject(raw) || hasForbiddenOwnKey(raw) || !isNonNegInt(raw.id)) {
    return null;
  }
  const boxes = mapStrict(raw.boxes, 0, LIMITS.boxes, (b) => copyFiniteNums(b, 6, 6));
  const frames = mapStrict(raw.frames, 1, LIMITS.frames, validateFrame);
  if (!boxes || !frames) {
    return null;
  }
  const room = Object.create(null);
  room.id = raw.id;
  room.boxes = boxes;
  room.frames = frames;
  return room;
}
function loadGallery() {
  const source = document.querySelector("#frames-json");
  const parsed = parseSafeJson(source ? source.textContent : "");
  if (!parsed.ok) {
    return parsed;
  }
  if (!Array.isArray(parsed.value) || parsed.value.length < 1 || parsed.value.length > LIMITS.rooms) {
    return { ok: false, reason: "镜头数据顶层必须为非空房间数组。" };
  }
  const rooms = mapStrict(parsed.value, 1, LIMITS.rooms, validateRoom);
  if (!rooms) {
    return { ok: false, reason: "镜头数据结构或数值校验失败，已拒绝加载。" };
  }
  return { ok: true, data: rooms };
}
function clampIndex(rawValue, length) {
  const num = Number(rawValue);
  if (!Number.isFinite(num)) {
    return 0;
  }
  const idx = Math.trunc(num);
  return Math.max(0, Math.min(length - 1, idx));
}
function syncRoomControl(rooms) {
  const roomEl = $("room");
  if (!roomEl) {
    return;
  }
  roomEl.disabled = false;
  while (roomEl.options.length > rooms.length) {
    roomEl.remove(roomEl.options.length - 1);
  }
  for (let i = roomEl.options.length; i < rooms.length; i++) {
    const opt = document.createElement("option");
    opt.value = String(i);
    opt.textContent = "展厅 " + rooms[i].id;
    roomEl.appendChild(opt);
  }
  roomEl.value = String(clampIndex(roomEl.value, rooms.length));
}
function syncFrameControl(room) {
  const frameEl = $("frame");
  if (!frameEl) {
    return;
  }
  frameEl.disabled = false;
  frameEl.min = "0";
  frameEl.max = String(room.frames.length - 1);
  frameEl.value = String(clampIndex(frameEl.value, room.frames.length));
}
function drawBackdrop() {
  const gradient = ctx.createLinearGradient(0, 0, 0, H);
  gradient.addColorStop(0, "#42657d");
  gradient.addColorStop(1, "#0b2028");
  ctx.fillStyle = gradient;
  ctx.fillRect(0, 0, W, H);
}
function renderError(message) {
  drawBackdrop();
  for (const id of ["room", "frame", "labels"]) {
    const el = $(id);
    if (el) {
      el.disabled = true;
    }
  }
  const display = $("status");
  if (display) {
    delete display.dataset.room;
    delete display.dataset.frame;
    display.textContent = message;
  }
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
const loadResult = loadGallery();
const gallery = loadResult.ok ? loadResult.data : null;
if (gallery) {
  syncRoomControl(gallery);
  syncFrameControl(gallery[clampIndex($("room").value, gallery.length)]);
  const labelsEl = $("labels");
  if (labelsEl) {
    labelsEl.disabled = false;
  }
}
function paint() {
  if (!gallery) {
    renderError(loadResult.reason);
    return;
  }
  const r = gallery[clampIndex($("room").value, gallery.length)];
  syncFrameControl(r);
  const f = r.frames[clampIndex($("frame").value, r.frames.length)];
  drawBackdrop();
  const display = $("status");
  display.dataset.room = String(r.id);
  display.dataset.frame = String(f.i);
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
    "/" +
    (r.frames.length - 1) +
    " · 镜臂 " +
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
  const el = $(id);
  if (el) {
    el.addEventListener("input", paint);
  }
}
paint();
