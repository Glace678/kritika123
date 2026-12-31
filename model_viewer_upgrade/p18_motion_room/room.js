"use strict";
/* 【模块职责】步迹对照室前端画布渲染与帧载荷校验，确保畸形或超限数据不破坏已有画面。
 * 【上下游】消费 p18_motion_view.py 的 meta 与 frame/<mode>/<row> JSON，输出至 #plot 与 #status。
 * 【不变量】先全量通过 parseFrame 校验且 revision 仍为最新，再调用 clearRect 与绘制；报错仅输出脱敏中文。
 * 【修改验证】运行 node model_viewer_upgrade/test_l181_motion_room_fuzz.cjs 及 Chromium 实测回归。
 */
const MAX_PATH_POINTS = 256;
const MAX_HEEL_POINTS = 256;
const MAX_COORD_ABS = 1e4;
const INVALID_FRAME_MSG = "帧数据格式无效，已保留上一帧画面";
const INVALID_JSON_MSG = "步态响应 JSON 格式无效，已保留上一帧画面";
const FALLBACK_ERROR_MSG = "读取步态数据失败，请稍后重试，已保留上一帧画面";

const one = (name) => {
  if (typeof document === "undefined") {
    return null;
  }
  return document.getElementById(name);
};
const plot = one("plot");
const g = plot ? plot.getContext("2d") : null;
const scale = 150;
const xy = (p) => [
  plot.width * 0.5 + p[1] * scale,
  plot.height * 0.72 - p[0] * scale,
];

class RoomError extends Error {
  constructor(message) {
    super(message);
    this.name = "RoomError";
  }
}

function isPlainObject(value) {
  if (value === null || typeof value !== "object" || Array.isArray(value)) {
    return false;
  }
  return Object.prototype.toString.call(value) === "[object Object]";
}

function isNonNegSafeInt(value) {
  return typeof value === "number" && Number.isSafeInteger(value) && value >= 0;
}

function parsePoint(point) {
  if (!Array.isArray(point) || point.length < 2) {
    throw new RoomError(INVALID_FRAME_MSG);
  }
  const x = point[0];
  const y = point[1];
  if (typeof x !== "number" || typeof y !== "number") {
    throw new RoomError(INVALID_FRAME_MSG);
  }
  if (!Number.isFinite(x) || !Number.isFinite(y)) {
    throw new RoomError(INVALID_FRAME_MSG);
  }
  if (Math.abs(x) > MAX_COORD_ABS || Math.abs(y) > MAX_COORD_ABS) {
    throw new RoomError(INVALID_FRAME_MSG);
  }
  return [x, y];
}

function parsePointList(list, maxLen) {
  if (!Array.isArray(list) || list.length > maxLen) {
    throw new RoomError(INVALID_FRAME_MSG);
  }
  const points = new Array(list.length);
  for (let i = 0; i < list.length; i += 1) {
    points[i] = parsePoint(list[i]);
  }
  return points;
}

function parsePose(pose) {
  if (!isPlainObject(pose)) {
    throw new RoomError(INVALID_FRAME_MSG);
  }
  const path = parsePointList(pose.path, MAX_PATH_POINTS);
  const heels = parsePointList(pose.heels, MAX_HEEL_POINTS);
  return { path, heels };
}

function parseMatch(match, transition) {
  if (!isPlainObject(match) || !isNonNegSafeInt(match.frame)) {
    throw new RoomError(INVALID_FRAME_MSG);
  }
  if (typeof match.cost !== "number" || !Number.isFinite(match.cost) || match.cost < 0) {
    throw new RoomError(INVALID_FRAME_MSG);
  }
  const pose = parsePose(match.pose);
  if (!isPlainObject(transition)) {
    throw new RoomError(INVALID_FRAME_MSG);
  }
  if (typeof transition.state !== "string" || transition.state.trim().length === 0) {
    throw new RoomError(INVALID_FRAME_MSG);
  }
  return {
    frame: match.frame,
    cost: match.cost,
    pose,
    transitionState: transition.state,
  };
}

function parseFrame(d) {
  if (!isPlainObject(d) || !isPlainObject(d.observed)) {
    throw new RoomError(INVALID_FRAME_MSG);
  }
  if (!isNonNegSafeInt(d.observed.frame)) {
    throw new RoomError(INVALID_FRAME_MSG);
  }
  const observedPose = parsePose(d.observed);
  const observed = {
    frame: d.observed.frame,
    path: observedPose.path,
    heels: observedPose.heels,
  };
  if (d.match === null || d.match === undefined) {
    return { observed, match: null, transitionState: null };
  }
  const parsed = parseMatch(d.match, d.transition);
  return {
    observed,
    match: {
      frame: parsed.frame,
      cost: parsed.cost,
      pose: parsed.pose,
    },
    transitionState: parsed.transitionState,
  };
}

function formatError(error) {
  if (error instanceof RoomError && typeof error.message === "string") {
    return error.message;
  }
  return FALLBACK_ERROR_MSG;
}

function line(points, color, dash) {
  g.strokeStyle = color;
  g.lineWidth = 2;
  g.setLineDash(dash);
  g.beginPath();
  points.map(xy).forEach(([x, y], i) => {
    if (i === 0) {
      g.moveTo(x, y);
    } else {
      g.lineTo(x, y);
    }
  });
  g.stroke();
  g.setLineDash([]);
}

function layer(p, color) {
  line([[0, 0], ...p.path], color, [7, 4]);
  p.heels.forEach((v) => {
    const [x, y] = xy(v);
    g.beginPath();
    g.strokeStyle = color;
    g.arc(x, y, 6, 0, 2 * Math.PI);
    g.stroke();
  });
}

function renderFrame(frame) {
  g.clearRect(0, 0, plot.width, plot.height);
  line(
    [
      [0, -1],
      [0, 1],
    ],
    "#476067",
    [],
  );
  line(
    [
      [-0.45, 0],
      [1.4, 0],
    ],
    "#476067",
    [],
  );
  layer(frame.observed, "#79e5ce");
  let cue = "原片旁路，未查询索引";
  if (frame.match) {
    layer(frame.match.pose, "#ffc082");
    cue = `候选源帧 ${frame.match.frame} · 代价 ${frame.match.cost.toFixed(3)} · ${frame.transitionState}`;
  }
  one("status").textContent = `观测源帧 ${frame.observed.frame}｜${cue}`;
}

let revision = 0;

async function request(key) {
  const r = await fetch(key);
  if (!r.ok) {
    throw new RoomError(`无法读取所选步态（HTTP ${r.status}）`);
  }
  try {
    return await r.json();
  } catch (parseErr) {
    throw new RoomError(INVALID_JSON_MSG, { cause: parseErr });
  }
}

async function draw() {
  const seq = ++revision;
  try {
    const raw = await request(`frame/${one("mode").value}/${one("row").value}`);
    if (seq !== revision) {
      return;
    }
    const frame = parseFrame(raw);
    if (seq !== revision) {
      return;
    }
    renderFrame(frame);
  } catch (error) {
    if (seq === revision) {
      one("status").textContent = formatError(error);
    }
  }
}

async function start() {
  try {
    const m = await request("meta");
    one("row").max = m.holdout.rows - 1;
    one("scope").textContent =
      `索引 ${m.train.rows} 个有效窗 @ ${m.train.rate_hz} Hz；独立观测 ${m.holdout.rows} 窗 @ ${m.holdout.rate_hz} Hz。`;
    await draw();
  } catch (e) {
    one("status").textContent = formatError(e);
  }
}

if (typeof document !== "undefined" && one("row") && one("mode")) {
  one("row").addEventListener("input", draw);
  one("mode").addEventListener("change", draw);
  start();
}

if (typeof module !== "undefined" && module.exports) {
  module.exports = {
    MAX_PATH_POINTS,
    MAX_HEEL_POINTS,
    MAX_COORD_ABS,
    RoomError,
    parsePose,
    parseFrame,
    formatError,
  };
}
