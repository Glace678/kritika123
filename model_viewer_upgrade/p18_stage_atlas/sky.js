// 【模块职责】只在调节时间时绘制说明用天色。
// 【上游入口与下游输出】参数取自既有 Java 城镇时钟。
// 【线程模型与不变量】同步本地画布，黑夜不用白昼散射。
// 【安全修改指南】颜色是展厅展示，不是原版光照测量。
// Perez 相对亮度只用于太阳高于地平线；地平线以下用显式工坊夜色。只在滑杆变化时采样。
const tau = 2 * Math.PI;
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
function sample(mu, az, hr, deg, weather, tint) {
  const s = (deg * Math.PI) / 180,
    sy = Math.sin(s),
    sx = Math.cos(s),
    azSun = ((hr - 6) * tau) / 24;
  const night = [0.018, 0.03, 0.067],
    dusk = cap((sy + 0.13) / 0.24);
  if (dusk === 0) {
    return night;
  }
  const c = params(haze[weather]),
    y = Math.max(0, sy),
    a = Math.acos(cap(y));
  const dot = mu * y + Math.sqrt(1 - mu * mu) * sx * Math.cos(az - azSun);
  const field =
    s > 0
      ? distribution(mu, Math.acos(Math.min(1, Math.max(-1, dot))), c) /
        distribution(1, a, c)
      : 1;
  const top = [0.14, 0.3, 0.53],
    low = [0.61, 0.57, 0.49];
  return top.map((color, i) => {
    const base =
      (color * mu + low[i] * (1 - mu)) *
      (0.5 + 1.5 * tint[i]) *
      Math.max(0.1, field);
    return (1 - dusk) * night[i] + (dusk * base) / (1 + base);
  });
}
export function paint(canvas, row) {
  const [, hr, deg, w, wet, ...rgb] = row,
    ctx = canvas.getContext("2d"),
    cw = canvas.width,
    ch = canvas.height;
  const img = ctx.createImageData(cw, ch);
  for (let y = 0; y < ch; y++) {
    for (let x = 0; x < cw; x++) {
      const v = sample(
          1 - (y + 0.5) / ch,
          ((x + 0.5) * tau) / cw,
          hr,
          deg,
          w,
          rgb,
        ),
        off = (y * cw + x) * 4;
      for (let k = 0; k < 3; k++) {
        img.data[off + k] = Math.round(255 * cap(v[k]) ** (1 / 2.2));
      }
      img.data[off + 3] = 255;
    }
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
