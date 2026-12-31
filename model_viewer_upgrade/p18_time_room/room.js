/* 【职责】独立本机双席练习的键盘、触摸和时间轴画面。
 * 【上下游】本机练习状态、真实手势 → 按序控制；返回时间房画布与足底观察。
 * 【不变量】不合并或丢弃用户动作，释放不得被早先按下请求反超；过期读不能覆盖新分叉。
 * 【复核】真实 Edge 的延迟请求、指针捕获丢失和倒带回包，以及原600帧真实入口。 */
const by = (id) => document.getElementById(id),
  arena = by("arena"),
  rig = by("rig");
const g = arena.getContext("2d"),
  p = rig.getContext("2d");
let running = false,
  serial = 0,
  controlVersion = 0,
  pendingControls = 0,
  controlTail = Promise.resolve();
function backdrop(ctx, w, h) {
  ctx.fillStyle = "#111f31";
  ctx.fillRect(0, 0, w, h);
  ctx.strokeStyle = "#293b4e";
  ctx.lineWidth = 1;
  for (let x = 20; x < w; x += 30) {
    ctx.beginPath();
    ctx.moveTo(x, 20);
    ctx.lineTo(x, h - 18);
    ctx.stroke();
  }
  for (let y = 20; y < h; y += 30) {
    ctx.beginPath();
    ctx.moveTo(20, y);
    ctx.lineTo(w - 18, y);
    ctx.stroke();
  }
}
function dots(v, dashed) {
  g.save();
  g.lineWidth = dashed ? 3 : 2;
  g.setLineDash(dashed ? [4, 3] : []);
  for (let i = 0; i < 2; i++) {
    const x = 290 + v[i * 2] * 60,
      y = 147 + v[i * 2 + 1] * 55;
    g.beginPath();
    g.arc(x, y, dashed ? 14 : 8, 0, Math.PI * 2);
    g.strokeStyle = ["#67d3ca", "#edaa7e"][i];
    if (dashed) {
      g.strokeStyle = "#90c4fb";
    }
    if (!dashed) {
      g.fillStyle = g.strokeStyle;
      g.fill();
    }
    g.stroke();
  }
  g.restore();
}
function render(s) {
  backdrop(g, 580, 300);
  dots(s.self, false);
  if (s.ghost) {
    g.globalAlpha = 0.65;
    dots(s.ghost, true);
    g.globalAlpha = 1;
  }
  const ghost = s.ghost ? "｜幽灵源帧 " + s.ghost_source_tick : "";
  by("clock").textContent =
    "当前 " +
    s.tick +
    "｜分叉 " +
    s.generation +
    "｜可保存 " +
    s.retained +
    " 帧" +
    ghost;
}
async function refresh() {
  if (running || pendingControls || document.hidden) {
    return;
  }
  const version = controlVersion;
  running = true;
  try {
    const r = await fetch("state");
    if (!r.ok) {
      throw Error();
    }
    const state = await r.json();
    if (version === controlVersion && !document.hidden) {
      render(state);
    }
  } catch {
    if (version === controlVersion && !document.hidden) {
      by("clock").textContent = "未绑定本机 60 Hz 所有者。";
    }
  } finally {
    running = false;
  }
}
// The local owner executes arrival order. Keep commands and input changes in
// dispatch order so a later release cannot be overtaken by an older press.
function action(event) {
  controlVersion++;
  pendingControls++;
  controlTail = controlTail.then(() => performAction(event)).finally(() => {
    pendingControls--;
  });
}
async function performAction(event) {
  try {
    const r = await fetch("control", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(event),
    });
    const j = await r.json();
    if (!r.ok) {
      throw Error(j.error);
    }
    if (j.result?.self) {
      render(j.result);
    }
    if (event.op === "command") {
      by("reply").textContent = j.result?.sha256
        ? "已存 " + j.result.frames + " 帧｜" + j.result.sha256
        : "已执行 " + event.text;
    }
  } catch (e) {
    by("reply").textContent = "未执行：" + e.message;
  }
}
by("command").closest("form").onsubmit = (e) => {
  e.preventDefault();
  action({ op: "command", text: by("command").value });
};
const pending = new Map(),
  axes = {
    ArrowLeft: [-1, 0],
    ArrowRight: [1, 0],
    ArrowUp: [0, -1],
    ArrowDown: [0, 1],
    a: [-1, 0],
    d: [1, 0],
    w: [0, -1],
    s: [0, 1],
  };
function sendMove() {
  const a = [0, 0];
  for (const v of pending.values()) {
    a[0] += v[0];
    a[1] += v[1];
  }
  action({ op: "move", x: Math.sign(a[0]), z: Math.sign(a[1]) });
}
for (const b of document.querySelectorAll("[data-move]")) {
  b.onpointerdown = (e) => {
    b.setPointerCapture(e.pointerId);
    pending.set(e.pointerId, b.dataset.move.split(",").map(Number));
    sendMove();
  };
  const release = (event) => {
    if (pending.delete(event.pointerId)) {
      sendMove();
    }
  };
  b.onpointerup = b.onpointercancel = b.onlostpointercapture = release;
}
for (const b of document.querySelectorAll("[data-action]")) {
  b.onclick = () => action({ op: "action", kind: b.dataset.action });
}
document.addEventListener("keydown", (e) => {
  if (e.target.matches("input,select") || e.repeat || !axes[e.key]) {
    return;
  }
  e.preventDefault();
  pending.set(e.key, axes[e.key]);
  sendMove();
});
document.addEventListener("keyup", (e) => {
  if (pending.delete(e.key)) {
    sendMove();
  }
});
function releaseAll() {
  if (pending.size) {
    pending.clear();
    sendMove();
  }
}
window.addEventListener("blur", releaseAll);
document.addEventListener("visibilitychange", () => {
  if (document.hidden) {
    releaseAll();
  }
});
function faceCue(c) {
  if (!c) {
    return;
  }
  const x = 350,
    y = 58 - c.breath * 3;
  p.save();
  p.translate(x, y);
  p.rotate((c.chest * Math.PI) / 900);
  p.strokeStyle = "#a2bbb5";
  p.lineWidth = 4;
  p.beginPath();
  p.moveTo(-19, 24);
  p.lineTo(0, 18);
  p.lineTo(19, 24);
  p.stroke();
  p.translate(c.neck * 0.12, 0);
  p.strokeStyle = "#e1bc9b";
  p.lineWidth = 2;
  p.beginPath();
  p.ellipse(0, 0, 13, 17, 0, 0, 2 * Math.PI);
  p.stroke();
  p.strokeStyle = "#87d2d8";
  p.beginPath();
  const eye = c.eye * 0.12;
  p.moveTo(-7 + eye, -2);
  p.lineTo(-7 + eye, 1 - 3 * c.blink);
  p.moveTo(5 + eye, -2);
  p.lineTo(5 + eye, 1 - 3 * c.blink);
  p.stroke();
  p.restore();
}
function feet(s) {
  backdrop(p, 420, 300);
  const all = s.legs.flatMap((l) => l.source);
  const mx = all.reduce((a, q) => a + q[0], 0) / all.length,
    mz = all.reduce((a, q) => a + q[2], 0) / all.length;
  const point = (v, i) => [
    210 + (v[0] - mx) * 145 + (v[2] - mz) * 90 + (i ? 28 : -28),
    254 - v[1] * 190 + (v[2] - mz) * 20,
  ];
  for (const [i, leg] of s.legs.entries()) {
    const draw = (chain, ink, width) => {
      p.strokeStyle = ink;
      p.lineWidth = width;
      p.beginPath();
      chain.forEach((q, n) => {
        const [x, y] = point(q, i);
        if (n) {
          p.lineTo(x, y);
        }
        else {
          p.moveTo(x, y);
        }
      });
      p.stroke();
    };
    draw(leg.source, "#758392", 3);
    draw(leg.solved, i ? "#e6af7e" : "#7ccac4", 4);
    const q = point([leg.target[0], leg.ground_y, leg.target[2]], i);
    p.fillStyle = "#dfd1a7";
    p.fillRect(q[0] - 18, q[1], 36, 2);
  }
  faceCue(s.artist_cues);
  by("foot-text").textContent =
    "源帧 " +
    s.frame +
    "｜骨盆 " +
    (s.pelvis_shift_m * 100).toFixed(2) +
    " cm｜着地标记 " +
    s.legs.filter((l) => l.planted).length +
    " 个｜" +
    s.surface;
}
async function sample() {
  const mine = ++serial;
  try {
    const r = await fetch("rig/" + by("surface").value + "/" + by("row").value);
    if (!r.ok) {
      throw Error();
    }
    const s = await r.json();
    if (mine === serial) {
      feet(s);
    }
  } catch {
    if (mine === serial) {
      by("foot-text").textContent = "当前观测不可用。";
    }
  }
}
by("row").oninput = sample;
by("surface").onchange = sample;
fetch("rig-meta")
  .then((r) => (r.ok ? r.json() : null))
  .then((m) => {
    if (m) {
      by("row").max = m.observed_rows - 1;
      sample();
    }
  });
refresh();
setInterval(refresh, 100);
