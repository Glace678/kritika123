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
let revision = 0;
async function request(key) {
  const r = await fetch(key);
  if (!r.ok) {
    throw Error(`无法读取所选步态（HTTP ${r.status}）`);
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
  try {
    const m = await request("meta");
    one("row").max = m.holdout.rows - 1;
    one("scope").textContent =
      `索引 ${m.train.rows} 个有效窗 @ ${m.train.rate_hz} Hz；独立观测 ${m.holdout.rows} 窗 @ ${m.holdout.rate_hz} Hz。`;
    await draw();
  } catch (e) {
    one("status").textContent = e.message;
  }
}
one("row").addEventListener("input", draw);
one("mode").addEventListener("change", draw);
start();
