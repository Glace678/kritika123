// 【模块职责】呈现工坊同一真实音频、几何报告和后端计算的触觉时间轴。
// 【上下游】只取本机已选静态场景；普通音频控件与可选手柄标准双马达出口。
// 【不变量】零强度、停止、切换失焦都复位，不声称系统调度等于物理反馈。
// 【修改指南】不要扩为系统 HID 或读取设备标识；没有手柄时仍提供可看的粗频谱。
const el = (k) => document.getElementById(k);
const audio = el("audio"),
  plot = el("plot"),
  select = el("scene");
let record = null,
  version = 0,
  last = -1,
  raf = 0,
  activeActuator = null;

function clampFinite(value, min, max, fallback = 0) {
  if (!Number.isFinite(value)) {
    return fallback;
  }
  return Math.min(max, Math.max(min, value));
}

function resetMotor() {
  if (activeActuator?.reset) {
    activeActuator.reset().catch(() => {
      el("device").textContent = "设备未接受复位。";
    });
  }
  activeActuator = null;
  last = -1;
}
function stop() {
  audio.pause();
  audio.currentTime = 0;
  resetMotor();
  cancelAnimationFrame(raf);
}
function draw(time) {
  const c = plot.getContext("2d"),
    w = plot.width,
    h = plot.height;
  c.fillStyle = "#1b1920";
  c.fillRect(0, 0, w, h);
  if (!record) {
    return;
  }
  const all = record.haptics,
    d = record.input_frames / record.sr;
  let peak = 0.009;
  for (let i = 0; i < all.length; i++) {
    const row = all[i];
    if (!row) {
      continue;
    }
    for (let k = 1; k <= 3; k++) {
      const val = row[k];
      if (Number.isFinite(val) && val > peak) {
        peak = val;
      }
    }
  }
  for (let k = 0; k < 3; k++) {
    c.strokeStyle = ["#ffc386", "#8dd6bf", "#c3adff"][k];
    c.lineWidth = 2;
    c.beginPath();
    all.forEach((row, i) => {
      const x = 12 + ((w - 24) * row[0]) / d,
        y = h - 16 - ((h - 34) * row[k + 1]) / peak;
      if (i === 0) {
        c.moveTo(x, y);
      } else {
        c.lineTo(x, y);
      }
    });
    c.stroke();
  }
  const x = 12 + (w - 24) * Math.min(1, time / d);
  c.fillStyle = "#fff6dc";
  c.fillRect(x, 6, 1.5, h - 12);
}
function frame() {
  if (!record) {
    return;
  }
  const time = audio.currentTime;
  plot.dataset.playing = time >= 0.09 ? "yes" : "no";
  plot.dataset.seconds = time.toFixed(3);
  draw(time);
  const i = record.haptics.findLastIndex((x) => x[0] <= time);
  if (i !== last && i >= 0) {
    pulse(i);
  }
  if (!audio.paused && !audio.ended) {
    raf = requestAnimationFrame(frame);
  }
}
function pulse(i) {
  last = i;
  const power = clampFinite(Number(el("strength").value), 0, 100, 0) / 100;
  if (power <= 0 || document.hidden) {
    return;
  }
  const pad = Array.from(navigator.getGamepads?.() || []).find(
    (x) => x?.vibrationActuator?.playEffect,
  );
  if (!pad) {
    el("device").textContent = "未检测到支持标准双马达的手柄；未发出振动。";
    return;
  }
  const v = record.haptics[i];
  if (!v) {
    return;
  }
  const rawStrong = Number.isFinite(v[4]) ? v[4] : 0;
  const rawWeak = Number.isFinite(v[5]) ? v[5] : 0;
  activeActuator = pad.vibrationActuator;
  activeActuator
    .playEffect("dual-rumble", {
      duration: 40,
      startDelay: 0,
      strongMagnitude: clampFinite(rawStrong * power, 0, 1, 0),
      weakMagnitude: clampFinite(rawWeak * power, 0, 1, 0),
    })
    .then(() => {
      el("device").textContent = "已请求系统双马达；网页不能测量真实振幅。";
    })
    .catch(() => {
      el("device").textContent = "设备未接受这次双马达请求。";
    });
}
async function choose() {
  stop();
  record = null;
  const n = ++version;
  el("play").disabled = true;
  const key = select.value;
  try {
    const res = await fetch(key + ".json");
    if (!res.ok) {
      throw new Error("请用 --p18-acoustics 指定本机已核对的声学库。");
    }
    const r = await res.json();
    if (n !== version) {
      return;
    }
    record = r;
    const g = r.geometry;
    el("geometry").textContent =
      "阻挡 " +
      g.blocked +
      "/" +
      g.rays +
      " 条探测线 · 直达 " +
      g.distance.toFixed(2) +
      " 米 · 绕行 " +
      (g.detour ? g.detour.toFixed(2) + " 米" : "无") +
      " · 早反射 " +
      (g.echo_path ? g.echo_path.toFixed(2) + " 米" : "无");
    audio.src = key + ".wav";
    audio.load();
    draw(0);
    el("play").disabled = false;
    el("status").textContent =
      "48 kHz 立体声 · " + r.haptics.length + " 个频谱时刻 · 本机自制音源";
    plot.dataset.case = key;
    plot.dataset.hapticFrames = String(r.haptics.length);
  } catch (e) {
    el("status").textContent = e.message;
  }
}
el("strength").oninput = () => {
  const pct = clampFinite(Number(el("strength").value), 0, 100, 0);
  el("pct").textContent = pct + "%";
  if (pct === 0) {
    resetMotor();
  }
};
el("play").onclick = () => {
  audio.currentTime = 0;
  audio.play().catch((e) => {
    el("status").textContent = e.message;
  });
};
el("stop").onclick = stop;
select.onchange = choose;
audio.onplay = () => {
  cancelAnimationFrame(raf);
  frame();
};
audio.onpause = resetMotor;
audio.onended = resetMotor;
window.addEventListener("blur", resetMotor);
document.addEventListener("visibilitychange", () => {
  if (document.hidden) {
    stop();
  }
});
choose();
