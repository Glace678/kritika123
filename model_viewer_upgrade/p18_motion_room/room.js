"use strict";
const one = (name) => document.getElementById(name);
const plot = one("plot"),
  g = plot.getContext("2d"),
  scale = 150;
const xy = (p) => [
  plot.width * 0.5 + p[1] * scale,
  plot.height * 0.72 - p[0] * scale,
];
function line(points, color, dash) {
  g.strokeStyle = color;
  g.lineWidth = 2;
  g.setLineDash(dash);
  g.beginPath();
  points.map(xy).forEach(([x, y], i) => {
    if (i === 0) {
      g.moveTo(x, y);
    }
    else {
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
const MAX_ROWS = 1e6;
const MAX_RATE_HZ = 1e4;
let revision = 0;
function roomError(message) {
  const err = new Error(message);
  err.isRoomMessage = true;
  return err;
}
function isPlainObject(value) {
  return value !== null && typeof value === "object" && !Array.isArray(value);
}
function setControlsEnabled(enabled) {
  const disabled = !enabled;
  one("row").disabled = disabled;
  one("mode").disabled = disabled;
}
function parseMetaSection(section) {
  if (!isPlainObject(section)) {
    throw roomError("元信息格式或数值范围无效");
  }
  const { rows, rate_hz } = section;
  if (!Number.isSafeInteger(rows) || rows < 0 || rows > MAX_ROWS) {
    throw roomError("元信息格式或数值范围无效");
  }
  if (
    typeof rate_hz !== "number" ||
    !Number.isFinite(rate_hz) ||
    rate_hz <= 0 ||
    rate_hz > MAX_RATE_HZ
  ) {
    throw roomError("元信息格式或数值范围无效");
  }
  return { rows: rows === 0 ? 0 : rows, rate_hz };
}
function parseMeta(m) {
  if (!isPlainObject(m)) {
    throw roomError("元信息格式或数值范围无效");
  }
  return {
    train: parseMetaSection(m.train),
    holdout: parseMetaSection(m.holdout),
  };
}
async function request(key) {
  const r = await fetch(key);
  if (!r.ok) {
    throw roomError(`无法读取所选步态（HTTP ${r.status}）`);
  }
  return r.json();
}
async function draw() {
  const seq = ++revision;
  try {
    const d = await request(`frame/${one("mode").value}/${one("row").value}`);
    if (seq !== revision) {
      return;
    }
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
    layer(d.observed, "#79e5ce");
    let cue = "原片旁路，未查询索引";
    if (d.match) {
      layer(d.match.pose, "#ffc082");
      cue = `候选源帧 ${d.match.frame} · 代价 ${d.match.cost.toFixed(3)} · ${d.transition.state}`;
    }
    one("status").textContent = `观测源帧 ${d.observed.frame}｜${cue}`;
  } catch (error) {
    if (seq === revision) {
      one("status").textContent = error.message;
    }
  }
}
async function start() {
  setControlsEnabled(false);
  try {
    const meta = parseMeta(await request("meta"));
    one("scope").textContent =
      `索引 ${meta.train.rows} 个有效窗 @ ${meta.train.rate_hz} Hz；独立观测 ${meta.holdout.rows} 窗 @ ${meta.holdout.rate_hz} Hz。`;
    if (meta.holdout.rows === 0) {
      one("row").max = "0";
      one("row").value = "0";
      setControlsEnabled(false);
      one("status").textContent = "当前无独立观测窗可对照";
      return;
    }
    one("row").max = String(meta.holdout.rows - 1);
    one("row").value = "0";
    setControlsEnabled(true);
    await draw();
  } catch (e) {
    setControlsEnabled(false);
    one("row").max = "0";
    one("row").value = "0";
    one("status").textContent =
      e && e.isRoomMessage ? e.message : "无法初始化步迹对照数据";
  }
}
one("row").addEventListener("input", draw);
one("mode").addEventListener("change", draw);
start();
