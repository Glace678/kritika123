"use strict";
const canvas = document.querySelector("#scene"),
  g = canvas.getContext("2d"),
  read = document.querySelector("#read");
const field = { x: 20, y: 50, w: 550, h: 350 },
  ox = 3.3,
  oz = 3.4,
  span = 5.4;
const px = (x) => field.x + ((x - ox) * field.w) / span,
  pz = (z) => field.y + ((z - oz) * field.h) / span;
function lake(v) {
  for (let z = 0; z < 24; z++) {
    for (let x = 0; x < 24; x++) {
      const dep = v.water[z * 24 + x],
        bed = 0.1 + 0.055 * Math.cos(0.24 * x) * Math.sin(0.31 * z);
      const wave = v.filled ? dep + bed - 0.94 : 0;
      const tint = Math.max(0, Math.min(1, 0.5 + 31 * wave));
      const hue = v.filled ? 173 : 44,
        lum = v.filled ? 61 - 14 * dep + 18 * tint : 71;
      g.fillStyle = "hsl(" + hue + " 34% " + lum + "%)";
      g.fillRect(
        px(0.5 * x),
        pz(0.5 * z),
        (field.w * 0.5) / span + 1,
        (field.h * 0.5) / span + 1,
      );
    }
  }
}
function fibres(v) {
  for (let k = 0; k < 64; k++) {
    const x = px(3.9 + (k % 8) * 0.42),
      z = pz(4.35 + Math.floor(k / 8) * 0.42);
    g.strokeStyle = "#365535";
    g.lineWidth = 2;
    g.beginPath();
    g.moveTo(x, z);
    g.quadraticCurveTo(
      x + v.reed[k * 2] * 16,
      z - 7,
      x + v.reed[k * 2] * 36 + 3,
      z - 11 + v.reed[k * 2 + 1] * 24,
    );
    g.stroke();
  }
}
function floater(v) {
  for (let k = 0; k < 20; k++) {
    const x = px(v.cork[k * 3]),
      y = v.cork[k * 3 + 1],
      z = pz(v.cork[k * 3 + 2]) - y * 18;
    g.fillStyle = "hsl(32 49% " + (39 + Math.min(25, y * 14)) + "%)";
    g.beginPath();
    g.ellipse(x, z, 6, 4, -0.22, 0, 2 * Math.PI);
    g.fill();
    g.strokeStyle = "#614a36";
    g.lineWidth = 0.8;
    g.stroke();
  }
}
function visitor(v) {
  g.fillStyle = "#213e37";
  g.beginPath();
  g.arc(px(v.x), pz(v.z), 7, 0, Math.PI * 2);
  g.fill();
  g.strokeStyle = v.wet > 0.03 ? "#177084" : "#f7db9d";
  g.lineWidth = 1.1;
  for (let row = 0; row < 12; row++) {
    g.beginPath();
    for (let j = 0; j < 10; j++) {
      const k = (row * 10 + j) * 3;
      const x = px(v.cape[k]),
        y = pz(v.cape[k + 2]) - v.cape[k + 1] * 18;
      if (j === 0) {
        g.moveTo(x, y);
      }
      else {
        g.lineTo(x, y);
      }
    }
    g.stroke();
  }
}
function stamp(v) {
  const a = 605,
    b = 74,
    sz = 6;
  g.fillStyle = "#bcc29f";
  g.fillRect(a, b, 32 * sz, 32 * sz);
  for (let j = 0; j < 32; j++) {
    for (let i = 0; i < 32; i++) {
      const d = v.prints[j * 32 + i];
      if (d <= 0) {
        continue;
      }
      g.fillStyle = "rgba(46,43,29," + Math.min(1, d * 18) + ")";
      g.fillRect(a + i * sz, b + j * sz, sz, sz);
    }
  }
  g.fillStyle = "#244333";
  g.font = "16px system-ui";
  g.fillText("足下印迹  ·  跟随裁片", a, b - 12);
  g.font = "13px system-ui";
  g.fillText("深度 " + (v.print_peak * 1000).toFixed(1) + " mm", a, b + 218);
}
function paint(v) {
  g.clearRect(0, 0, 840, 460);
  g.fillStyle = "#edf0e3";
  g.fillRect(0, 0, 840, 460);
  g.save();
  g.beginPath();
  g.rect(field.x, field.y, field.w, field.h);
  g.clip();
  lake(v);
  fibres(v);
  floater(v);
  visitor(v);
  g.restore();
  stamp(v);
  g.fillStyle = "#1c3f33";
  g.font = "17px system-ui";
  g.fillText(v.filled ? "浅水池 / 原生深度场" : "干岸 / 无水对照", 20, 33);
  g.font = "14px system-ui";
  g.fillText("衣摆与棉束  ·  64 株芦苇  ·  20 枚软木单元", 20, 429);
  g.fillText("已解接扣  " + v.broken + " / " + v.bonds, 605, 326);
  g.fillText("水反作用积量  " + v.reaction.toFixed(2) + " N·s", 605, 350);
  g.fillText("原生微步  " + v.microsteps, 605, 374);
  read.dataset.tick = String(v.tick);
  read.dataset.broken = String(v.broken);
  read.dataset.marks = String(v.marks);
  read.textContent =
    "显示帧 " +
    v.tick +
    "  ·  水面偏移 " +
    (v.wave * 1000).toFixed(2) +
    " mm  ·  湿衣指标 " +
    v.wet.toFixed(3) +
    "  ·  芦苇最大弯量 " +
    v.reed_peak.toFixed(3) +
    "  ·  足印 " +
    v.marks +
    " 枚。";
}
async function fetchValue(url, options) {
  const r = await fetch(url, options);
  if (!r.ok) {
    throw Error("展景未打开或输入未被接受");
  }
  return r.json();
}
const buttons = [...document.querySelectorAll("button[data-k]")];
for (const button of buttons) {
  button.addEventListener("click", async () => {
    for (const b of buttons) {
      b.disabled = true;
    }
    try {
      paint(
        await fetchValue("move", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ action: button.dataset.k, frames: 24 }),
        }),
      );
    } catch (e) {
      read.textContent = e.message;
    } finally {
      for (const b of buttons) {
        b.disabled = false;
      }
    }
  });
}
fetchValue("frame")
  .then(paint)
  .catch((e) => (read.textContent = e.message));
