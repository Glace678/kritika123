// 【模块职责】把匿名世界坐标和已观测输出曲线画成本机教学复盘图，而非原角色模型。
// 【上下游】KD2 当前帧、有限镜头状态与选定轨道；只写画布。
// 【不变量】未知坐标不绘制、未知输出不画成零；没有场景几何时不假装完成碰撞。
// 【修改指南】改变投影必须保持左右轴连续；绝不能用被打伤害充当输出曲线。
const U = -2147483648;
const colors = ["#58e0c1", "#fe9575", "#8bb8ff", "#ffd375", "#ca9eff", "#91d69a"];
export function fresh() {
  return { x: 0, y: 2, z: -5, yaw: 0, pitch: 0.18, roll: 0 };
}
export function pick(stats, tick, hz, fallback) {
  let best = 0,
    who = fallback;
  for (const m of stats.peak_marks) {
    const gap = Math.abs(m.tick - tick);
    if (gap > hz * 2) {
      continue;
    }
    const score = m.strength / (1 + gap / hz);
    if (score > best) {
      best = score;
      who = m.track;
    }
  }
  return who;
}
function position(a) {
  if (!a || [a[0], a[1], a[2]].includes(U)) {
    return null;
  }
  return a.slice(0, 3).map((x) => x / 1000);
}
function project(cam, p, w, h) {
  const dx = p[0] - cam.x,
    dy = p[1] - cam.y,
    dz = p[2] - cam.z;
  const side = dx * Math.cos(cam.yaw) - dz * Math.sin(cam.yaw);
  const forward = dx * Math.sin(cam.yaw) + dz * Math.cos(cam.yaw);
  const z = forward * Math.cos(cam.pitch) - dy * Math.sin(cam.pitch);
  if (z <= 0.14) {
    return null;
  }
  const up = dy * Math.cos(cam.pitch) + forward * Math.sin(cam.pitch);
  const sx = side * Math.cos(cam.roll) - up * Math.sin(cam.roll);
  const sy = side * Math.sin(cam.roll) + up * Math.cos(cam.roll);
  return [w / 2 + (sx * h * 0.98) / z, h * 0.56 - (sy * h * 0.98) / z, z];
}
function camera(mode, manual, actors, focus, frame) {
  if (mode === "free") {
    return manual;
  }
  let p = position(actors[focus]);
  if (!p) {
    if (mode === "pov") {
      return manual;
    }
    p = actors.map(position).find(Boolean);
    if (!p) {
      return manual;
    }
  }
  if (mode === "pov") {
    const raw = actors[focus][3],
      yaw = raw === U ? manual.yaw : (raw * Math.PI) / 18000;
    return { x: p[0], y: p[1] + 0.85, z: p[2], yaw, pitch: 0.08, roll: 0 };
  }
  const yaw = 0.45 + 0.18 * Math.sin(frame * 0.005);
  return {
    x: p[0] - Math.sin(yaw) * 5.6,
    y: p[1] + 2.7,
    z: p[2] - Math.cos(yaw) * 5.6,
    yaw,
    pitch: 0.37,
    roll: 0
  };
}
function segment(c, cam, a, b, w, h) {
  const x = project(cam, a, w, h),
    y = project(cam, b, w, h);
  if (!x || !y) {
    return;
  }
  c.beginPath();
  c.moveTo(x[0], x[1]);
  c.lineTo(y[0], y[1]);
  c.stroke();
}
function actor(c, cam, a, i, focus, w, h) {
  const p = position(a);
  if (!p) {
    return;
  }
  const pix = project(cam, p, w, h);
  if (!pix) {
    return;
  }
  const [x, y, z] = pix,
    r = Math.min(40, Math.max(4, 58 / z));
  c.fillStyle = colors[i % colors.length];
  c.beginPath();
  c.arc(x, y, r, 0, 2 * Math.PI);
  c.fill();
  if (i === focus || (a[9] !== U && a[9] & 4)) {
    c.strokeStyle = i === focus ? "#e5fff9" : "#ffc078";
    c.beginPath();
    c.arc(x, y, r + 5, 0, 2 * Math.PI);
    c.stroke();
  }
  c.font = "13px system-ui";
  c.fillText("T" + (i + 1), x + r + 7, y - 3);
  c.fillStyle = "#b4c9cb";
  c.fillText(a[5] === U ? "HP —" : "HP " + a[5], x + r + 7, y + 13);
}
export function paint(canvas, actors, mode, manual, focus, frame) {
  const c = canvas.getContext("2d"),
    w = canvas.width,
    h = canvas.height;
  c.fillStyle = "#152330";
  c.fillRect(0, 0, w, h);
  const cam = camera(mode, manual, actors, focus, frame);
  c.strokeStyle = "#30434e";
  for (let k = -12; k <= 12; k++) {
    segment(c, cam, [-12, 0, k], [12, 0, k], w, h);
    segment(c, cam, [k, 0, -12], [k, 0, 12], w, h);
  }
  actors.forEach((a, i) => actor(c, cam, a, i, focus, w, h));
  c.fillStyle = "#d2e7e5";
  c.font = "12px system-ui";
  const missingPov = mode === "pov" && !position(actors[focus]);
  const note = missingPov ? "   ·   轨道位置未知，显示自由镜头" : "";
  c.fillText("轨道 " + (focus + 1) + "   ·   帧 " + frame + note, 13, 20);
}
export function chart(canvas, stats, focus) {
  const c = canvas.getContext("2d"),
    w = canvas.width,
    h = canvas.height;
  c.fillStyle = "#152330";
  c.fillRect(0, 0, w, h);
  const vals = stats.seconds.map((a) => a.dps[focus]),
    known = vals.filter((v) => v !== null);
  if (!known.length) {
    c.fillStyle = "#aac0c0";
    c.fillText("来源没有输出归因；DPS 未知", 9, 34);
    return;
  }
  const max = Math.max(1, ...known);
  c.strokeStyle = colors[focus % colors.length];
  c.beginPath();
  let last = null, connected = false;
  const isolated = [];
  vals.forEach((v, i) => {
    if (v === null) {
      if (last && !connected) {
        isolated.push(last);
      }
      last = null;
      connected = false;
      return;
    }
    const x = 5 + (i * (w - 10)) / Math.max(1, vals.length - 1);
    const y = h - 5 - (v * (h - 12)) / max;
    if (last) {
      c.lineTo(x, y);
      connected = true;
    } else {
      c.moveTo(x, y);
    }
    last = [x, y];
  });
  if (last && !connected) {
    isolated.push(last);
  }
  c.stroke();
  c.fillStyle = colors[focus % colors.length];
  for (const [x, y] of isolated) {
    c.fillRect(x - 1, y - 1, 2, 2);
  }
}
