// 【模块职责】只在调节时间时绘制说明用天色。
// 【上游入口与下游输出】参数取自既有 Java 城镇时钟。
// 【线程模型与不变量】同步本地画布，黑夜不用白昼散射。
// 【安全修改指南】颜色是展厅展示，不是原版光照测量。
// Perez 相对亮度只用于太阳高于地平线；地平线以下用显式工坊夜色。只在滑杆变化时采样。
const tau = 2 * Math.PI;
const gamma = 1 / 2.2;
const night = [0.018, 0.03, 0.067];
const top = [0.14, 0.3, 0.53];
const low = [0.61, 0.57, 0.49];
const cap = (x) => Math.max(0, Math.min(1, x));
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
let cosCache = new Float64Array(0);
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
function toByte(base, nightPart, dusk) {
  const v = nightPart + (dusk * base) / (1 + base);
  return Math.round(255 * cap(v) ** gamma);
}
function fillNight(data, pixels) {
  const r = Math.round(255 * cap(night[0]) ** gamma),
    g = Math.round(255 * cap(night[1]) ** gamma),
    b = Math.round(255 * cap(night[2]) ** gamma);
  for (let off = 0, end = pixels * 4; off < end; off += 4) {
    data[off] = r;
    data[off + 1] = g;
    data[off + 2] = b;
    data[off + 3] = 255;
  }
}
function fillCosDelta(cw, azSun) {
  if (cosCache.length < cw) {
    cosCache = new Float64Array(cw);
  }
  for (let x = 0; x < cw; x++) {
    cosCache[x] = Math.cos(((x + 0.5) * tau) / cw - azSun);
  }
  return cosCache;
}
function fillRow(data, off, cw, r, g, b) {
  for (let x = 0; x < cw; x++, off += 4) {
    data[off] = r;
    data[off + 1] = g;
    data[off + 2] = b;
    data[off + 3] = 255;
  }
}
function paintSky(data, cw, ch, s, sy, sx, azSun, dusk, weather, rgb) {
  const day = s > 0,
    c = params(haze[weather]),
    sunY = Math.max(0, sy),
    zenith = day ? distribution(1, Math.acos(cap(sunY)), c) : 1,
    [c0, c1, c2, c3, c4] = c;
  const tint0 = 0.5 + 1.5 * rgb[0],
    tint1 = 0.5 + 1.5 * rgb[1],
    tint2 = 0.5 + 1.5 * rgb[2];
  const night0 = (1 - dusk) * night[0],
    night1 = (1 - dusk) * night[1],
    night2 = (1 - dusk) * night[2];
  const cosDelta = day ? fillCosDelta(cw, azSun) : null;
  for (let y = 0; y < ch; y++) {
    const mu = 1 - (y + 0.5) / ch,
      invMu = 1 - mu,
      muSun = mu * sunY,
      rowSin = Math.sqrt(1 - mu * mu) * sx,
      muFactor = 1 + c0 * Math.exp(c1 / Math.max(0.015, mu));
    const base0 = (top[0] * mu + low[0] * invMu) * tint0,
      base1 = (top[1] * mu + low[1] * invMu) * tint1,
      base2 = (top[2] * mu + low[2] * invMu) * tint2;
    let off = y * cw * 4;
    if (!day) {
      fillRow(
        data,
        off,
        cw,
        toByte(base0, night0, dusk),
        toByte(base1, night1, dusk),
        toByte(base2, night2, dusk),
      );
      continue;
    }
    for (let x = 0; x < cw; x++, off += 4) {
      const dot = muSun + rowSin * cosDelta[x],
        g = Math.acos(Math.min(1, Math.max(-1, dot))),
        field =
          (muFactor * (1 + c2 * Math.exp(c3 * g) + c4 * Math.cos(g) ** 2)) /
          zenith,
        scale = Math.max(0.1, field);
      data[off] = toByte(base0 * scale, night0, dusk);
      data[off + 1] = toByte(base1 * scale, night1, dusk);
      data[off + 2] = toByte(base2 * scale, night2, dusk);
      data[off + 3] = 255;
    }
  }
}
export function paint(canvas, row) {
  const [, hr, deg, w, wet, ...rgb] = row,
    ctx = canvas.getContext("2d"),
    cw = canvas.width,
    ch = canvas.height;
  const img = ctx.createImageData(cw, ch),
    s = (deg * Math.PI) / 180,
    sy = Math.sin(s),
    sx = Math.cos(s),
    azSun = ((hr - 6) * tau) / 24,
    dusk = cap((sy + 0.13) / 0.24);
  if (dusk === 0) {
    fillNight(img.data, cw * ch);
  } else {
    paintSky(img.data, cw, ch, s, sy, sx, azSun, dusk, w, rgb);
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
