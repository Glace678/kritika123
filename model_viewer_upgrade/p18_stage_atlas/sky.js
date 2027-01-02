// 【模块职责】只在调节时间时绘制说明用天色。
// 【上游入口与下游输出】参数取自既有 Java 城镇时钟。
// 【线程模型与不变量】同步本地画布，黑夜不用白昼散射。
// 【安全修改指南】颜色是展厅展示，不是原版光照测量。
// Perez 相对亮度只用于太阳高于地平线；地平线以下用显式工坊夜色。只在滑杆变化时采样。
const tau = 2 * Math.PI;
const gamma = 1 / 2.2;
const cap = (x) => Math.max(0, Math.min(1, x));
const night = [0.018, 0.03, 0.067];
const nightBytes = night.map((v) => Math.round(255 * cap(v) ** gamma));
const top = [0.14, 0.3, 0.53];
const low = [0.61, 0.57, 0.49];
let cosDeltaCache = new Float64Array(0);
const chinese = {
  SUNNY: "晴",
  OVERCAST: "阴",
  RAIN: "雨",
  STORM: "雷雨",
  SNOW: "雪",
  AURORA: "极光",
};
const haze = {
  SUNNY: 2.4,
  OVERCAST: 5.0,
  RAIN: 6.0,
  STORM: 7.0,
  SNOW: 4.2,
  AURORA: 3.0,
};
function toByte(v) {
  return Math.round(255 * cap(v) ** gamma);
}
function distribution(mu, g, c) {
  return (
    (1 + c[0] * Math.exp(c[1] / Math.max(0.015, mu))) *
    (1 + c[2] * Math.exp(c[3] * g) + c[4] * Math.cos(g) ** 2)
  );
}
function params(t) {
  return [
    0.1787 * t - 1.463,
    -0.3554 * t + 0.4275,
    -0.0227 * t + 5.3251,
    0.1206 * t - 2.5771,
    -0.067 * t + 0.3703,
  ];
}
function fillNight(data, total) {
  const r = nightBytes[0],
    g = nightBytes[1],
    b = nightBytes[2];
  for (let off = 0; off < total; off += 4) {
    data[off] = r;
    data[off + 1] = g;
    data[off + 2] = b;
    data[off + 3] = 255;
  }
}
function fillCosDelta(cw, azSun) {
  if (cosDeltaCache.length !== cw) {
    cosDeltaCache = new Float64Array(cw);
  }
  for (let x = 0; x < cw; x++) {
    cosDeltaCache[x] = Math.cos(((x + 0.5) * tau) / cw - azSun);
  }
  return cosDeltaCache;
}
function paintTwilight(data, cw, ch, rgb, dusk) {
  const nightMix = 1 - dusk;
  const nightR = nightMix * night[0],
    nightG = nightMix * night[1],
    nightB = nightMix * night[2];
  const scale0 = 0.5 + 1.5 * rgb[0],
    scale1 = 0.5 + 1.5 * rgb[1],
    scale2 = 0.5 + 1.5 * rgb[2];
  let off = 0;
  for (let y = 0; y < ch; y++) {
    const mu = 1 - (y + 0.5) / ch,
      invMu = 1 - mu;
    const b0 = (top[0] * mu + low[0] * invMu) * scale0,
      b1 = (top[1] * mu + low[1] * invMu) * scale1,
      b2 = (top[2] * mu + low[2] * invMu) * scale2;
    const r = toByte(nightR + (dusk * b0) / (1 + b0)),
      g = toByte(nightG + (dusk * b1) / (1 + b1)),
      b = toByte(nightB + (dusk * b2) / (1 + b2));
    for (let x = 0; x < cw; x++) {
      data[off] = r;
      data[off + 1] = g;
      data[off + 2] = b;
      data[off + 3] = 255;
      off += 4;
    }
  }
}
function paintDay(data, cw, ch, hr, w, rgb, sy, sx, dusk) {
  const azSun = ((hr - 6) * tau) / 24,
    c = params(haze[w]),
    sunY = Math.max(0, sy),
    zenith = distribution(1, Math.acos(cap(sunY)), c);
  const cosDelta = fillCosDelta(cw, azSun);
  const nightMix = 1 - dusk;
  const nightR = nightMix * night[0],
    nightG = nightMix * night[1],
    nightB = nightMix * night[2];
  const scale0 = 0.5 + 1.5 * rgb[0],
    scale1 = 0.5 + 1.5 * rgb[1],
    scale2 = 0.5 + 1.5 * rgb[2];
  const c0 = c[0],
    c1 = c[1],
    c2 = c[2],
    c3 = c[3],
    c4 = c[4];
  let off = 0;
  for (let y = 0; y < ch; y++) {
    const mu = 1 - (y + 0.5) / ch,
      invMu = 1 - mu;
    const rowCos = mu * sunY,
      rowSin = Math.sqrt(1 - mu * mu) * sx;
    const muFactor = 1 + c0 * Math.exp(c1 / Math.max(0.015, mu));
    const row0 = (top[0] * mu + low[0] * invMu) * scale0,
      row1 = (top[1] * mu + low[1] * invMu) * scale1,
      row2 = (top[2] * mu + low[2] * invMu) * scale2;
    for (let x = 0; x < cw; x++) {
      const dot = rowCos + rowSin * cosDelta[x];
      const g = Math.acos(Math.min(1, Math.max(-1, dot)));
      const dist =
        muFactor * (1 + c2 * Math.exp(c3 * g) + c4 * Math.cos(g) ** 2);
      const gain = Math.max(0.1, dist / zenith);
      const b0 = row0 * gain,
        b1 = row1 * gain,
        b2 = row2 * gain;
      data[off] = toByte(nightR + (dusk * b0) / (1 + b0));
      data[off + 1] = toByte(nightG + (dusk * b1) / (1 + b1));
      data[off + 2] = toByte(nightB + (dusk * b2) / (1 + b2));
      data[off + 3] = 255;
      off += 4;
    }
  }
}
export function paint(canvas, row) {
  const [, hr, deg, w, wet, ...rgb] = row,
    ctx = canvas.getContext("2d"),
    cw = canvas.width,
    ch = canvas.height;
  const img = ctx.createImageData(cw, ch);
  const s = (deg * Math.PI) / 180,
    sy = Math.sin(s),
    sx = Math.cos(s),
    dusk = cap((sy + 0.13) / 0.24);
  if (dusk === 0) {
    fillNight(img.data, cw * ch * 4);
  } else if (s <= 0) {
    paintTwilight(img.data, cw, ch, rgb, dusk);
  } else {
    paintDay(img.data, cw, ch, hr, w, rgb, sy, sx, dusk);
  }
  ctx.putImageData(img, 0, 0);
  return (
    hr.toFixed(2) +
    " 时 · " +
    chinese[w] +
    " · 太阳 " +
    deg.toFixed(1) +
    "° · 地面湿度 " +
    wet.toFixed(2)
  );
}
