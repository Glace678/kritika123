// 【模块职责】道具剖面室纯函数 LOD 滞回死区与最小驻留帧控制器及 2D 展板绘制。
// 【上游入口与下游输出】读取原生只读路由网格与视距滑块；输出稳定 LOD 档位遥测与非破坏性剖面画布。
// 【线程模型与不变量】主线程只读绘制，绝不修改原版几何顶点数、体积与比例，无 DOM 时可独立运行纯函数。
// 【安全修改指南】保持与 zenith_lod_camera.js 阈值/滞回语义一致，并用 node --check 与定向测试验证。

export const DEFAULT_LOD_CONFIG = Object.freeze({
  boundaries: Object.freeze([480, 320, 200]),
  hysteresis: 0.12,
  minDwellFrames: 8,
  baseScale: 63,
});

export function normalizeLodConfig(config = {}) {
  const rawBounds = Array.isArray(config.boundaries)
    ? config.boundaries
    : DEFAULT_LOD_CONFIG.boundaries;
  const boundaries = rawBounds
    .map((v) => Number(v))
    .filter((v) => Number.isFinite(v) && v > 0);
  const rawHyst = Number(config.hysteresis ?? DEFAULT_LOD_CONFIG.hysteresis);
  const hysteresis = Number.isFinite(rawHyst)
    ? Math.max(0, Math.min(0.49, rawHyst))
    : DEFAULT_LOD_CONFIG.hysteresis;
  const rawDwell = Number(
    config.minDwellFrames ?? DEFAULT_LOD_CONFIG.minDwellFrames,
  );
  const minDwellFrames = Number.isFinite(rawDwell)
    ? Math.max(1, Math.floor(rawDwell))
    : DEFAULT_LOD_CONFIG.minDwellFrames;
  const rawScale = Number(config.baseScale ?? DEFAULT_LOD_CONFIG.baseScale);
  const baseScale =
    Number.isFinite(rawScale) && rawScale > 0
      ? rawScale
      : DEFAULT_LOD_CONFIG.baseScale;
  return { boundaries, hysteresis, minDwellFrames, baseScale };
}

export function scaleFromDistance(
  distance,
  baseScale = DEFAULT_LOD_CONFIG.baseScale,
) {
  const d = Number(distance);
  if (!Number.isFinite(d) || d <= 0) {
    return baseScale;
  }
  return baseScale / d;
}

export function project(p, n, scale = DEFAULT_LOD_CONFIG.baseScale) {
  const x = p[0];
  const y = p[1];
  const z = p[2] + n;
  return [
    440 + (x * 0.92 - y * 0.46) * scale,
    218 - (z * 0.86 + y * 0.69 + x * 0.29) * scale,
    x * 0.4 + y * 0.77 + z * 0.46,
  ];
}

export function computeProjectedPixels(
  pieces,
  scale = DEFAULT_LOD_CONFIG.baseScale,
) {
  if (!Array.isArray(pieces) || pieces.length === 0) {
    return 0;
  }
  let minX = Infinity;
  let maxX = -Infinity;
  let minY = Infinity;
  let maxY = -Infinity;
  for (let index = 0; index < pieces.length; index += 1) {
    const offset = (index - (pieces.length - 1) / 2) * 1.45;
    const positions = pieces[index]?.positions ?? [];
    for (const point of positions) {
      const [px, py] = project(point, offset, scale);
      if (px < minX) minX = px;
      if (px > maxX) maxX = px;
      if (py < minY) minY = py;
      if (py > maxY) maxY = py;
    }
  }
  if (!Number.isFinite(minX)) {
    return 0;
  }
  return Math.max(maxX - minX, maxY - minY);
}

export function targetLodWithHysteresis(
  pixels,
  currentLevel,
  config = DEFAULT_LOD_CONFIG,
) {
  const { boundaries, hysteresis } = normalizeLodConfig(config);
  const clamped = Math.max(0, Math.min(boundaries.length, currentLevel));
  if (pixels === Infinity) {
    return 0;
  }
  if (!Number.isFinite(pixels)) {
    return clamped;
  }
  const safePixels = Math.max(0, pixels);
  let level = clamped;
  while (level > 0 && safePixels > boundaries[level - 1] * (1 + hysteresis)) {
    level -= 1;
  }
  while (
    level < boundaries.length &&
    safePixels < boundaries[level] * (1 - hysteresis)
  ) {
    level += 1;
  }
  return level;
}

function makeLodSnapshot(state, minDwellFrames, switched = false) {
  return {
    level: state.level,
    label: "LOD" + state.level,
    pendingLevel: state.pendingLevel,
    dwellFrames: state.dwellFrames,
    minDwellFrames,
    switchCount: state.switchCount,
    switched,
    pixels: state.lastPixels,
  };
}

function stepLodState(state, pixels, cfg) {
  if (Number.isFinite(pixels)) {
    state.lastPixels = Math.max(0, pixels);
  }
  const target = targetLodWithHysteresis(pixels, state.level, cfg);
  if (target === state.level) {
    state.pendingLevel = null;
    state.dwellFrames = 0;
    return makeLodSnapshot(state, cfg.minDwellFrames, false);
  }
  state.dwellFrames = state.pendingLevel === target ? state.dwellFrames + 1 : 1;
  state.pendingLevel = target;
  if (state.dwellFrames >= cfg.minDwellFrames) {
    state.level = state.pendingLevel;
    state.pendingLevel = null;
    state.dwellFrames = 0;
    state.switchCount += 1;
    return makeLodSnapshot(state, cfg.minDwellFrames, true);
  }
  return makeLodSnapshot(state, cfg.minDwellFrames, false);
}

export function createLodController(config = {}, initialLevel = 0) {
  const cfg = normalizeLodConfig(config);
  const clampLevel = (lvl) =>
    Math.max(0, Math.min(cfg.boundaries.length, Math.floor(lvl)));
  const state = {
    level: clampLevel(initialLevel),
    pendingLevel: null,
    dwellFrames: 0,
    switchCount: 0,
    lastPixels: 0,
  };
  return {
    config: cfg,
    step: (pixels) => stepLodState(state, pixels, cfg),
    snapshot: () => makeLodSnapshot(state, cfg.minDwellFrames, false),
    reset(nextLevel = 0) {
      state.level = clampLevel(nextLevel);
      state.pendingLevel = null;
      state.dwellFrames = 0;
      state.switchCount = 0;
      state.lastPixels = 0;
      return makeLodSnapshot(state, cfg.minDwellFrames, false);
    },
  };
}

export function selectLodPieces(mesh, lodLevel) {
  if (Array.isArray(mesh?.lods) && mesh.lods.length > 0) {
    const idx = Math.max(0, Math.min(mesh.lods.length - 1, lodLevel));
    const candidate = mesh.lods[idx];
    if (Array.isArray(candidate) && candidate.length > 0) {
      return candidate;
    }
  }
  return mesh?.pieces ?? [];
}

export function lodRenderPolicy(lodLevel) {
  if (lodLevel <= 0) {
    return { lineWidth: 0.5, strokeNonCap: true, strokeCap: true };
  }
  if (lodLevel === 1) {
    return { lineWidth: 0.4, strokeNonCap: true, strokeCap: true };
  }
  return { lineWidth: 0.35, strokeNonCap: false, strokeCap: true };
}

function surface(shape, index, total, scale) {
  const offset = (index - (total - 1) / 2) * 1.45;
  const pts = shape.positions.map((p) => project(p, offset, scale));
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

function drawFace(g, face, t, policy) {
  const { v, cap, corner } = face;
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
  if (cap ? policy.strokeCap : policy.strokeNonCap) {
    g.strokeStyle = cap ? "#8d674a" : "#355b69";
    g.lineWidth = policy.lineWidth;
    g.stroke();
  }
}

function updateTelemetry(el, state, viewWidth, viewHeight) {
  const lodRead = el("lod-read");
  const covRead = el("lod-coverage");
  if (lodRead) {
    const suffix =
      state.pendingLevel !== null
        ? " (驻留 " + state.dwellFrames + "/" + state.minDwellFrames + ")"
        : "";
    lodRead.value = state.label + suffix;
  }
  if (covRead) {
    const ratio = (state.pixels / Math.max(viewWidth, viewHeight)) * 100;
    covRead.value =
      Math.round(state.pixels) + " px (" + ratio.toFixed(1) + "%)";
  }
}

function currentScale(ctx) {
  const distInput = ctx.el("distance");
  const dist = distInput ? Number(distInput.value) : 1;
  const distRead = ctx.el("distance-read");
  if (distRead) {
    distRead.value = dist.toFixed(2) + "×";
  }
  return scaleFromDistance(dist);
}

function scheduleDwellTick(ctx, state) {
  if (state.pendingLevel === null || ctx.dwellRaf) {
    return;
  }
  ctx.dwellRaf = requestAnimationFrame(() => {
    ctx.dwellRaf = 0;
    paintRoom(ctx);
  });
}

function paintRoom(ctx) {
  if (!ctx.mesh) {
    return;
  }
  const t = Number(ctx.el("cool").value);
  ctx.el("cool-read").value = t.toFixed(1) + " s";
  const scale = currentScale(ctx);
  const pixels = computeProjectedPixels(ctx.mesh.pieces, scale);
  const state = ctx.lod.step(pixels);
  const policy = lodRenderPolicy(state.level);
  const activePieces = selectLodPieces(ctx.mesh, state.level);
  ctx.g.fillStyle = "#172838";
  ctx.g.fillRect(0, 0, ctx.view.width, ctx.view.height);
  ctx.g.font = "12px system-ui";
  ctx.g.fillStyle = "#a0b9c8";
  ctx.g.fillText("SECTION / CLOSED SOLIDS", 18, 28);
  const faces = activePieces
    .flatMap((p, i) => surface(p, i, activePieces.length, scale))
    .sort((a, b) => a.depth - b.depth);
  for (const face of faces) {
    drawFace(ctx.g, face, t, policy);
  }
  updateTelemetry(ctx.el, state, ctx.view.width, ctx.view.height);
  scheduleDwellTick(ctx, state);
}

function formatStatusText(next) {
  const first = next.steps[0];
  const last = next.steps.at(-1);
  const total = next.pieces.reduce((x, p) => x + p.volume, 0);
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

async function loadRoom(ctx) {
  const request = ++ctx.serial;
  const a = Number(ctx.el("angle").value);
  const d = Number(ctx.el("depth").value);
  ctx.el("angle-read").value = a + "°";
  try {
    const r = await fetch("view/" + a + "/" + d);
    if (!r.ok) {
      throw new Error("HTTP " + r.status);
    }
    const next = await r.json();
    if (request !== ctx.serial) {
      return;
    }
    ctx.mesh = next;
    paintRoom(ctx);
    ctx.el("status").textContent = formatStatusText(next);
  } catch (err) {
    if (request !== ctx.serial) {
      return;
    }
    ctx.mesh = null;
    ctx.g.clearRect(0, 0, ctx.view.width, ctx.view.height);
    ctx.el("status").textContent = "此剖面不可用或未启用；未显示旧结果。";
    if (err && typeof console !== "undefined") {
      console.warn("p18_prop_room load failed:", err.message || err);
    }
  }
}

function bindRoomEvents(ctx) {
  const onLoad = () => loadRoom(ctx);
  const onPaint = () => paintRoom(ctx);
  ctx.el("angle").onchange = onLoad;
  ctx.el("depth").onchange = onLoad;
  ctx.el("cool").oninput = onPaint;
  const distInput = ctx.el("distance");
  if (distInput) {
    distInput.oninput = onPaint;
  }
  ctx.view.onpointerdown = (e) => {
    ctx.drag = { x: e.clientX, a: Number(ctx.el("angle").value) };
    ctx.view.setPointerCapture(e.pointerId);
  };
  ctx.view.onpointerup = (e) => {
    if (!ctx.drag) {
      return;
    }
    const delta = (e.clientX - ctx.drag.x) / 4;
    ctx.el("angle").value = Math.round(
      Math.max(-35, Math.min(35, ctx.drag.a + delta)),
    );
    ctx.drag = null;
    loadRoom(ctx);
  };
  ctx.view.onpointercancel = () => {
    ctx.drag = null;
  };
}

function bootPropRoom() {
  const el = (id) => document.getElementById(id);
  const view = el("view");
  if (!view) {
    return;
  }
  const ctx = {
    el,
    view,
    g: view.getContext("2d"),
    lod: createLodController(),
    mesh: null,
    serial: 0,
    drag: null,
    dwellRaf: 0,
  };
  bindRoomEvents(ctx);
  loadRoom(ctx);
}

if (typeof document !== "undefined") {
  bootPropRoom();
}
