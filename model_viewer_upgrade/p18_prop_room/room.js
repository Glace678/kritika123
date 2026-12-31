// 【模块职责】渲染本机双孔展板剖面爆炸图，并在 Canvas2D 绘制前执行顶点/索引清洗与安全 AABB 对焦。
// 【上下游】请求 p18_prop_view.py 的只读 JSON 路由，向 #view 画布绘制投影面并在 #status 输出诊断信息。
// 【线程模型与不变量】单线程序列号防旧请求覆盖；任何异常输入不得向 Canvas2D 输出非有限或超界坐标。
// 【验证】运行 node model_viewer_upgrade/p18_prop_room/test_l182_aabb_guards.mjs 验证对抗用例与展板回归。

export const MAX_COORD_EXTENT = 100_000;
export const EPSILON = 1e-9;
export const DEFAULT_SCALE = 63;
export const REFERENCE_RADIUS = Math.hypot(3.5, 2.5, 1.0);
export const MIN_SAFE_RADIUS = 0.5;
export const MIN_SAFE_SCALE = 1e-4;
export const MAX_SAFE_SCALE = 250;
const MAX_CANVAS_COORD = 1e5;

export class GeometryGuardError extends Error {
  constructor(code, message) {
    super(message);
    this.name = "GeometryGuardError";
    this.code = code;
  }
}

function assertValidBoundsPair(min, max, label) {
  if (!Array.isArray(min) || !Array.isArray(max) || min.length !== 3 || max.length !== 3) {
    throw new GeometryGuardError("INVALID_BOUNDS", label + "包围盒结构非法");
  }
  for (let axis = 0; axis < 3; axis++) {
    const lo = min[axis];
    const hi = max[axis];
    if (typeof lo !== "number" || typeof hi !== "number" || !Number.isFinite(lo) || !Number.isFinite(hi)) {
      throw new GeometryGuardError("NON_FINITE_COORDS", label + "包围盒包含非有限极值（NaN/Infinity）");
    }
    if (lo > hi) {
      throw new GeometryGuardError("INVERTED_BOUNDS", label + "检测到倒置包围盒（min > max）");
    }
    if (Math.abs(lo) > MAX_COORD_EXTENT || Math.abs(hi) > MAX_COORD_EXTENT) {
      throw new GeometryGuardError("COSMIC_COORDS", label + "包围盒超出安全尺度上限（±" + MAX_COORD_EXTENT + "）");
    }
  }
}

function checkOptionalBounds(container, label) {
  for (const key of ["aabb", "bounds"]) {
    const raw = container[key];
    if (raw === undefined || raw === null) {
      continue;
    }
    if (Array.isArray(raw) && raw.length === 2) {
      assertValidBoundsPair(raw[0], raw[1], label);
    } else if (typeof raw === "object") {
      assertValidBoundsPair(raw.min, raw.max, label);
    } else {
      throw new GeometryGuardError("INVALID_BOUNDS", label + "包围盒字段格式非法");
    }
  }
}

function sanitizePositions(positions, pieceIdx) {
  if (!Array.isArray(positions) || positions.length === 0) {
    throw new GeometryGuardError("EMPTY_MESH", "分段 " + pieceIdx + " 为空网格（顶点数为 0）");
  }
  const clean = [];
  for (let i = 0; i < positions.length; i++) {
    const p = positions[i];
    if (!Array.isArray(p) || p.length !== 3) {
      throw new GeometryGuardError("INVALID_VERTEX", "分段 " + pieceIdx + " 顶点 " + i + " 非三元坐标");
    }
    for (let axis = 0; axis < 3; axis++) {
      const v = p[axis];
      if (typeof v !== "number" || !Number.isFinite(v)) {
        throw new GeometryGuardError("NON_FINITE_COORDS", "检测到非有限顶点坐标（NaN/Infinity）");
      }
      if (Math.abs(v) > MAX_COORD_EXTENT) {
        throw new GeometryGuardError("COSMIC_COORDS", "检测到超宇宙尺度坐标（超出 ±" + MAX_COORD_EXTENT + "）");
      }
    }
    clean.push([p[0], p[1], p[2]]);
  }
  return clean;
}

function sanitizeTriangles(triangles, vertexCount, pieceIdx) {
  if (!Array.isArray(triangles) || triangles.length === 0) {
    throw new GeometryGuardError("EMPTY_MESH", "分段 " + pieceIdx + " 缺少有效三角面");
  }
  const clean = [];
  for (let i = 0; i < triangles.length; i++) {
    const tri = triangles[i];
    if (!Array.isArray(tri) || tri.length !== 3) {
      throw new GeometryGuardError("INVALID_INDEX", "分段 " + pieceIdx + " 三角面 " + i + " 索引数非法");
    }
    for (let k = 0; k < 3; k++) {
      const idx = tri[k];
      if (!Number.isInteger(idx) || idx < 0 || idx >= vertexCount) {
        throw new GeometryGuardError("OUT_OF_RANGE_INDEX", "检测到越界三角索引（索引 " + idx + "）");
      }
    }
    clean.push([tri[0], tri[1], tri[2]]);
  }
  return clean;
}

function accumulatePositionBounds(p, min, max) {
  if (!Array.isArray(p) || p.length !== 3) {
    throw new GeometryGuardError("INVALID_VERTEX", "顶点坐标格式非法");
  }
  for (let axis = 0; axis < 3; axis++) {
    const v = p[axis];
    if (typeof v !== "number" || !Number.isFinite(v)) {
      throw new GeometryGuardError("NON_FINITE_COORDS", "检测到非有限顶点坐标（NaN/Infinity）");
    }
    if (Math.abs(v) > MAX_COORD_EXTENT) {
      throw new GeometryGuardError("COSMIC_COORDS", "检测到超宇宙尺度坐标（超出 ±" + MAX_COORD_EXTENT + "）");
    }
    if (v < min[axis]) {
      min[axis] = v;
    }
    if (v > max[axis]) {
      max[axis] = v;
    }
  }
}

export function computeSafeBounds(pieces) {
  if (!Array.isArray(pieces) || pieces.length === 0) {
    throw new GeometryGuardError("EMPTY_MESH", "空网格：pieces 列表为空");
  }
  const min = [Infinity, Infinity, Infinity];
  const max = [-Infinity, -Infinity, -Infinity];
  let vertexCount = 0;
  for (let i = 0; i < pieces.length; i++) {
    const piece = pieces[i];
    if (!piece || typeof piece !== "object") {
      throw new GeometryGuardError("INVALID_PIECE", "分段 " + i + " 结构非法");
    }
    checkOptionalBounds(piece, "分段 " + i + " ");
    if (!Array.isArray(piece.positions) || piece.positions.length === 0) {
      throw new GeometryGuardError("EMPTY_MESH", "分段 " + i + " 顶点为空");
    }
    for (const p of piece.positions) {
      accumulatePositionBounds(p, min, max);
      vertexCount++;
    }
  }
  if (vertexCount === 0) {
    throw new GeometryGuardError("EMPTY_MESH", "空网格：无有效顶点");
  }
  assertValidBoundsPair(min, max, "全局");
  const extents = [max[0] - min[0], max[1] - min[1], max[2] - min[2]];
  const center = [(min[0] + max[0]) / 2, (min[1] + max[1]) / 2, (min[2] + max[2]) / 2];
  const radius = Math.hypot(extents[0] / 2, extents[1] / 2, extents[2] / 2);
  const maxExtent = Math.max(extents[0], extents[1], extents[2]);
  const volume = extents[0] * extents[1] * extents[2];
  const isDegenerate = maxExtent < EPSILON || volume < EPSILON;
  const effectiveRadius = Math.max(radius, MIN_SAFE_RADIUS);
  const rawScale = DEFAULT_SCALE * (REFERENCE_RADIUS / effectiveRadius);
  const scale = Math.min(MAX_SAFE_SCALE, Math.max(MIN_SAFE_SCALE, rawScale));
  return { min, max, center, extents, radius, scale, isDegenerate };
}

export function sanitizeMeshPayload(raw) {
  if (!raw || typeof raw !== "object") {
    throw new GeometryGuardError("INVALID_PAYLOAD", "剖面载荷不是有效对象");
  }
  checkOptionalBounds(raw, "载荷");
  if (!Array.isArray(raw.pieces) || raw.pieces.length === 0) {
    throw new GeometryGuardError("EMPTY_MESH", "空网格：未包含任何实体分段");
  }
  const pieces = raw.pieces.map((piece, idx) => {
    if (!piece || typeof piece !== "object") {
      throw new GeometryGuardError("INVALID_PIECE", "分段 " + idx + " 不是有效对象");
    }
    checkOptionalBounds(piece, "分段 " + idx + " ");
    const positions = sanitizePositions(piece.positions, idx);
    const triangles = sanitizeTriangles(piece.triangles, positions.length, idx);
    return {
      ...piece,
      positions,
      triangles,
      old_caps: Array.isArray(piece.old_caps) ? piece.old_caps : [],
      cap_corner_uv: Array.isArray(piece.cap_corner_uv) ? piece.cap_corner_uv : [],
      cap_begin: typeof piece.cap_begin === "number" ? piece.cap_begin : triangles.length,
    };
  });
  const bounds = computeSafeBounds(pieces);
  return { ...raw, pieces, bounds };
}

export function project(p, n, bounds) {
  const cx = bounds ? bounds.center[0] : 0;
  const cy = bounds ? bounds.center[1] : 0;
  const cz = bounds ? bounds.center[2] : 0;
  const scale = bounds ? bounds.scale : DEFAULT_SCALE;
  const x = p[0] - cx;
  const y = p[1] - cy;
  const z = p[2] - cz + n;
  return [
    440 + (x * 0.92 - y * 0.46) * scale,
    218 - (z * 0.86 + y * 0.69 + x * 0.29) * scale,
    x * 0.4 + y * 0.77 + z * 0.46,
  ];
}

function isSafeCanvasPoint(pt) {
  return (
    Array.isArray(pt) &&
    Number.isFinite(pt[0]) &&
    Number.isFinite(pt[1]) &&
    Math.abs(pt[0]) <= MAX_CANVAS_COORD &&
    Math.abs(pt[1]) <= MAX_CANVAS_COORD
  );
}

function surface(shape, index, total, bounds) {
  const offset = (index - (total - 1) / 2) * 1.45;
  const pts = shape.positions.map((p) => project(p, offset, bounds));
  const remembered = new Map(
    shape.old_caps.map(([i, layer, uv]) => [i, { layer, uv }]),
  );
  return shape.triangles.map((ids, i) => {
    const v = ids.map((id) => pts[id]);
    const current = i >= shape.cap_begin;
    const prior = remembered.get(i);
    const cap = current || !!prior;
    let corner = [];
    if (current) {
      corner = shape.cap_corner_uv.slice(
        6 * (i - shape.cap_begin),
        6 * (i - shape.cap_begin) + 6,
      );
    } else if (prior && prior.uv) {
      corner = prior.uv;
    }
    return { v, cap, corner, depth: (v[0][2] + v[1][2] + v[2][2]) / 3 };
  });
}

function tint(t, uv) {
  const a = Math.exp(-t / 1.3);
  const s = uv.length ? 0.8 + 0.2 * Math.cos(11 * (uv[0] + uv[1])) : 1;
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

function formatSuccessStatus(next) {
  if (next.bounds && next.bounds.isDegenerate) {
    return "几何降级：检测到退化零体积网格，已启用有界最小包围半径回退。";
  }
  if (!Array.isArray(next.steps) || next.steps.length === 0) {
    return next.pieces.length + " 个封闭实体（安全包围盒已对焦）。";
  }
  const first = next.steps[0];
  const last = next.steps.at(-1);
  const total = next.pieces.reduce((x, p) => x + (Number.isFinite(p.volume) ? p.volume : 0), 0);
  return (
    next.pieces.length +
    " 个封闭实体｜首层 " +
    first.loops +
    " 条环、" +
    first.holes +
    " 个孔｜总体积 " +
    total.toFixed(4) +
    "｜最近一次原生网格耗时 " +
    (last.native_ns / 1e6).toFixed(3) +
    " ms"
  );
}

function classifyHttpError(status, detail) {
  if (status === 404) {
    return "此剖面不可用或未启用（HTTP 404）；未显示旧结果。";
  }
  if (status === 422) {
    const suffix = detail ? "（" + detail + "）" : "";
    return "几何熔断：后端拒绝异常网格载荷（HTTP 422）" + suffix + "；未显示旧结果。";
  }
  return "剖面服务返回异常状态（HTTP " + status + "）；未显示旧结果。";
}

function drawMesh(g, view, mesh, t) {
  g.fillStyle = "#172838";
  g.fillRect(0, 0, view.width, view.height);
  g.font = "12px system-ui";
  g.fillStyle = "#a0b9c8";
  g.fillText("SECTION / CLOSED SOLIDS", 18, 28);
  const faces = mesh.pieces
    .flatMap((p, i) => surface(p, i, mesh.pieces.length, mesh.bounds))
    .sort((a, b) => a.depth - b.depth);
  for (const { v, cap, corner } of faces) {
    if (!isSafeCanvasPoint(v[0]) || !isSafeCanvasPoint(v[1]) || !isSafeCanvasPoint(v[2])) {
      continue;
    }
    g.beginPath();
    g.moveTo(v[0][0], v[0][1]);
    g.lineTo(v[1][0], v[1][1]);
    g.lineTo(v[2][0], v[2][1]);
    g.closePath();
    const sy = v[1][1] - v[0][1];
    const sx = v[1][0] - v[0][0];
    const facing = sx * (v[2][1] - v[0][1]) - sy * (v[2][0] - v[0][0]) < 0;
    const surfaceColor = facing ? "#548397" : "#345868";
    g.fillStyle = cap ? tint(t, corner) : surfaceColor;
    g.fill();
    g.strokeStyle = cap ? "#8d674a" : "#355b69";
    g.lineWidth = 0.5;
    g.stroke();
  }
}

async function fetchPayload(fetchFn, a, d) {
  let response;
  try {
    response = await fetchFn("view/" + a + "/" + d);
  } catch {
    return { error: "网络或路由不可用（无法连接剖面服务）；未显示旧结果。" };
  }
  if (!response.ok) {
    return { error: classifyHttpError(response.status, response.statusText || "") };
  }
  try {
    return { raw: await response.json() };
  } catch {
    return { error: "几何熔断：剖面载荷 JSON 解析失败；未显示旧结果。" };
  }
}

function formatRuntimeError(err) {
  if (err instanceof GeometryGuardError) {
    return "几何熔断：" + err.message + "；未显示旧结果。";
  }
  const detail = err && err.message ? err.message : "未知错误";
  return "渲染异常：" + detail + "；未显示旧结果。";
}

export function initRoom(doc = globalThis.document, fetchFn = globalThis.fetch) {
  const el = (id) => doc.getElementById(id);
  const view = el("view");
  const g = view.getContext("2d");
  let mesh = null;
  let serial = 0;
  let drag = null;

  function paint() {
    if (!mesh) {
      return;
    }
    const t = Number(el("cool").value);
    el("cool-read").value = t.toFixed(1) + " s";
    drawMesh(g, view, mesh, t);
  }

  function resetWithMessage(message) {
    mesh = null;
    g.clearRect(0, 0, view.width, view.height);
    el("status").textContent = message;
  }

  async function load() {
    const request = ++serial;
    const a = Number(el("angle").value);
    const d = Number(el("depth").value);
    el("angle-read").value = a + "°";
    const result = await fetchPayload(fetchFn, a, d);
    if (request !== serial) {
      return;
    }
    if (result.error) {
      resetWithMessage(result.error);
      return;
    }
    try {
      mesh = sanitizeMeshPayload(result.raw);
      paint();
      el("status").textContent = formatSuccessStatus(mesh);
    } catch (err) {
      resetWithMessage(formatRuntimeError(err));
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
  return { load, paint, getMesh: () => mesh };
}

if (typeof document !== "undefined" && document.getElementById("view")) {
  const controller = initRoom(document, globalThis.fetch.bind(globalThis));
  controller.load();
}
