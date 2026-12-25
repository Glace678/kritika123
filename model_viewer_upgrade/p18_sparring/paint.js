/* 【模块职责】把本机服务器坐标画成可读的道场示意，不播放原版模型或动作。
 * 【上下游】只读已提交的快照；输出实体描边、教学墙面、预警圈和可选的轻柔提示音。
 * 【不变量】不改 HP、瞄点或时钟；每个警报只在用户启用声音后播放一次。
 * 【修改指南】颜色配合形状、编号和文字，不用全屏闪光表达预警。 */
import { readPrefs, warningInk } from "/zenith/accessibility/prefs.js";
let display = readPrefs();
window.addEventListener("storage", () => {
  display = readPrefs();
});
const ink = {
  ground: "#162630",
  grid: "#25404a",
  player: "#88d7c5",
  mob: "#e6b18d",
  warn: "#f5d17b",
  wall: "#8098a1"
};
function circle(ctx, x, y, r) {
  ctx.beginPath();
  ctx.arc(x, y, r, 0, Math.PI * 2);
}
function at(p, center, w, h, scale) {
  return [w * 0.5 + (p[0] - center[0]) * scale, h * 0.5 + (p[2] - center[2]) * scale];
}
function body(ctx, m, center, w, h, k) {
  const [x, y] = at(m.position, center, w, h, k);
  ctx.strokeStyle = ink.mob;
  ctx.lineWidth = 2;
  circle(ctx, x, y, Math.max(8, m.observed_radius * k));
  ctx.stroke();
  ctx.fillStyle = ink.mob;
  ctx.font = "bold 12px sans-serif";
  ctx.textAlign = "center";
  ctx.fillText(String(m.serial), x, y + 4);
}
function ring(ctx, m, r, w, h, k) {
  if (!m.warning_aim || m.warning_due_tick < r.tick) {
    return false;
  }
  const [x, y] = at(m.warning_aim, r.player_position, w, h, k);
  ctx.save();
  ctx.strokeStyle = warningInk(ink.warn, display);
  ctx.lineWidth = 3;
  ctx.setLineDash([7, 5]);
  circle(ctx, x, y, 0.82 * k);
  ctx.stroke();
  ctx.setLineDash([]);
  ctx.fillStyle = warningInk(ink.warn, display);
  ctx.textAlign = "center";
  ctx.fillText("! 预警 " + String(m.serial), x, y - 0.82 * k - 6);
  ctx.restore();
  return true;
}
function terrain(ctx, r, w, h, k) {
  ctx.fillStyle = ink.ground;
  ctx.fillRect(0, 0, w, h);
  ctx.strokeStyle = ink.grid;
  ctx.lineWidth = 1;
  const x0 = (w * 0.5 - r.player_position[0] * k) % k,
    z0 = (h * 0.5 - r.player_position[2] * k) % k;
  ctx.beginPath();
  for (let x = x0; x < w; x += k) {
    ctx.moveTo(x, 0);
    ctx.lineTo(x, h);
  }
  for (let y = z0; y < h; y += k) {
    ctx.moveTo(0, y);
    ctx.lineTo(w, y);
  }
  ctx.stroke();
  if (r.wall) {
    const a = at([2, 0, -1.1], r.player_position, w, h, k);
    ctx.fillStyle = ink.wall;
    ctx.fillRect(a[0], a[1], 0.35 * k, 2.2 * k);
  }
}
function player(ctx, r, x, y) {
  ctx.fillStyle = ink.player;
  ctx.beginPath();
  ctx.moveTo(x, y - 12);
  ctx.lineTo(x + 10, y + 7);
  ctx.lineTo(x - 10, y + 7);
  ctx.closePath();
  ctx.fill();
  if (r.player_guard || r.player_evading) {
    ctx.strokeStyle = ink.player;
    ctx.lineWidth = 3;
    circle(ctx, x, y, 17);
    ctx.stroke();
  }
}
export function draw(canvas, r) {
  const ctx = canvas.getContext("2d"),
    w = canvas.width,
    h = canvas.height,
    k = Math.min(w / 17, h / 10);
  terrain(ctx, r, w, h, k);
  let warnings = 0;
  for (const m of r.npcs) {
    body(ctx, m, r.player_position, w, h, k);
    if (ring(ctx, m, r, w, h, k)) {
      warnings++;
    }
  }
  player(ctx, r, w * 0.5, h * 0.5);
  canvas.dataset.rings = String(warnings);
  canvas.dataset.currentTick = String(r.tick);
  if (warnings) {
    canvas.dataset.lastRingTick = String(r.tick);
  }
}
export class Cues {
  constructor() {
    this.ctx = null;
    this.seen = new Set();
    this.played = 0;
    this.soundWanted = false;
    this.soundChoice = 0;
  }
  async toggle() {
    const choice = ++this.soundChoice;
    this.soundWanted = !this.soundWanted;
    if (!this.soundWanted) {
      return false;
    }
    let ready;
    try {
      ready = await this.enable();
    } catch (error) {
      if (choice !== this.soundChoice) {
        return null;
      }
      this.soundWanted = false;
      throw error;
    }
    // Returning null means the device response belongs to a previous click.
    if (choice !== this.soundChoice) {
      return null;
    }
    this.soundWanted = ready;
    return ready;
  }
  async enable() {
    if (!this.ctx) {
      const A = window.AudioContext || window.webkitAudioContext;
      if (!A) {
        return false;
      }
      this.ctx = new A();
    }
    await this.ctx.resume();
    return this.ctx.state === "running";
  }
  reset() {
    this.seen.clear();
  }
  recent(r, enabled) {
    const fresh = r.events.filter((e) => e.kind === "telegraph" && e.due >= r.tick);
    for (const e of fresh) {
      const key = e.serial + ":" + e.begin;
      if (this.seen.has(key)) {
        continue;
      }
      this.seen.add(key);
      if (enabled && this.ctx && this.ctx.state === "running") {
        this.chime(e.serial);
      }
    }
    if (this.seen.size > 96) {
      this.seen = new Set(fresh.map((e) => e.serial + ":" + e.begin));
    }
  }
  chime(serial) {
    const ctx = this.ctx,
      now = ctx.currentTime,
      osc = ctx.createOscillator(),
      gain = ctx.createGain();
    osc.type = "sine";
    osc.frequency.setValueAtTime(345 + 30 * Math.min(serial, 8), now);
    gain.gain.setValueAtTime(0.0001, now);
    gain.gain.exponentialRampToValueAtTime(0.036, now + 0.014);
    gain.gain.exponentialRampToValueAtTime(0.0001, now + 0.16);
    osc.connect(gain);
    gain.connect(ctx.destination);
    osc.onended = () => {
      osc.disconnect();
      gain.disconnect();
    };
    osc.start(now);
    osc.stop(now + 0.17);
    this.played++;
  }
}
