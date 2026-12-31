// 【模块职责】同构求值主城 64 位昼夜天气时钟并在调节时间时绘制说明用天色。
// 【上游入口与下游输出】参数与算法严格对齐 Java TownWeatherClockService；输出画布像素与状态文案。
// 【线程模型与不变量】纯函数按 UTC epochMillis 确定性求值，无可变全局状态，黑夜不用白昼散射。
// 【安全修改指南】保持原版六态天气色温、转移矩阵与 Perez 散射系数不变，校验须阻断 NaN 像素。
// Perez 相对亮度只用于太阳高于地平线；地平线以下用显式工坊夜色。只在滑杆变化时采样。
const tau = 2 * Math.PI;
const cap = (x) => Math.max(0, Math.min(1, x));
export const GAME_DAY_MS = 4320000;
export const WEATHER_WINDOW_MS = 900000;
export const GAME_MINUTE_MS = 3000;
const GAME_DAY_MS_BIG = 4320000n;
const WEATHER_WINDOW_MS_BIG = 900000n;
const GOLDEN_GAMMA = 0x9e3779b97f4a7c15n;
const SEED_XOR = 0x517cc1b727220a95n;
const MIX13_A = 0xbf58476d1ce4e5b9n;
const MIX13_B = 0x94d049bb133111ebn;
const INT64_MIN = -(1n << 63n);
const DOUBLE_UNIT = 1 / 9007199254740992;
const NIGHT_RGB = [0.018, 0.03, 0.067];

const WEATHERS = [
  { name: "SUNNY", wetness: 0.05, tintR: 1.0, tintG: 0.98, tintB: 0.94 },
  { name: "OVERCAST", wetness: 0.2, tintR: 0.8, tintG: 0.84, tintB: 0.9 },
  { name: "RAIN", wetness: 0.85, tintR: 0.62, tintG: 0.7, tintB: 0.82 },
  { name: "STORM", wetness: 1.0, tintR: 0.48, tintG: 0.54, tintB: 0.68 },
  { name: "SNOW", wetness: 0.45, tintR: 0.86, tintG: 0.92, tintB: 1.0 },
  { name: "AURORA", wetness: 0.25, tintR: 0.56, tintG: 0.94, tintB: 0.88 },
];

const MARKOV = [
  [0.55, 0.25, 0.1, 0.02, 0.04, 0.04],
  [0.25, 0.35, 0.25, 0.08, 0.05, 0.02],
  [0.15, 0.3, 0.35, 0.15, 0.03, 0.02],
  [0.1, 0.3, 0.4, 0.15, 0.03, 0.02],
  [0.25, 0.25, 0.05, 0.02, 0.35, 0.08],
  [0.35, 0.2, 0.05, 0.02, 0.13, 0.25],
];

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

function floorModBig(a, b) {
  const r = a % b;
  return r < 0n ? r + b : r;
}

function floorDivBig(a, b) {
  const q = a / b;
  const r = a % b;
  return r < 0n ? q - 1n : q;
}

function splittableNextDouble(seed) {
  let z = BigInt.asUintN(64, seed + GOLDEN_GAMMA);
  z = BigInt.asUintN(64, (z ^ (z >> 30n)) * MIX13_A);
  z = BigInt.asUintN(64, (z ^ (z >> 27n)) * MIX13_B);
  z = z ^ (z >> 31n);
  return Number(z >> 11n) * DOUBLE_UNIT;
}

function toEpochBigInt(epochMillis) {
  if (typeof epochMillis === "bigint") {
    return BigInt.asIntN(64, epochMillis);
  }
  if (typeof epochMillis === "number" && Number.isFinite(epochMillis)) {
    return BigInt.asIntN(64, BigInt(Math.trunc(epochMillis)));
  }
  return null;
}

function stepMarkov(state, u) {
  const row = MARKOV[state];
  let acc = 0.0;
  for (let j = 0; j < row.length; j++) {
    acc += row[j];
    if (u <= acc) {
      return j;
    }
  }
  return WEATHERS.length - 1;
}

export function weatherForWindow(windowIndex) {
  const idx = toEpochBigInt(windowIndex);
  if (idx === null) {
    return WEATHERS[0];
  }
  let base;
  if (idx >= 0n) {
    base = idx > 16n ? idx - 16n : 0n;
  } else if (idx < INT64_MIN + 16n) {
    base = INT64_MIN;
  } else {
    base = idx - 16n;
  }
  let state = 0;
  for (let step = base; step <= idx; step++) {
    const seed = BigInt.asUintN(64, step * GOLDEN_GAMMA) ^ SEED_XOR;
    state = stepMarkov(state, splittableNextDouble(seed));
  }
  return WEATHERS[state];
}

export function sampleTownClock(epochMillis) {
  const ms = toEpochBigInt(epochMillis);
  if (ms === null) {
    return null;
  }
  const dayOffset = floorModBig(ms, GAME_DAY_MS_BIG);
  const gameHour = (Number(dayOffset) / GAME_DAY_MS) * 24.0;
  const solarRad = ((gameHour - 6.0) / 24.0) * tau;
  const sinSolar = Math.sin(solarRad);
  const solarDeg =
    (Math.asin(Math.max(-1.0, Math.min(1.0, sinSolar))) * 180.0) / Math.PI;
  const weather = weatherForWindow(floorDivBig(ms, WEATHER_WINDOW_MS_BIG));
  const daylight = 0.25 + 0.75 * Math.max(0.0, sinSolar);
  return [
    Number(ms),
    gameHour,
    solarDeg,
    weather.name,
    weather.wetness,
    daylight * weather.tintR,
    daylight * weather.tintG,
    daylight * weather.tintB,
  ];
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
function isValidTint(tint) {
  return (
    Array.isArray(tint) &&
    tint.length >= 3 &&
    Number.isFinite(tint[0]) &&
    Number.isFinite(tint[1]) &&
    Number.isFinite(tint[2])
  );
}
function sample(mu, az, hr, deg, weather, tint) {
  if (
    !Number.isFinite(mu) ||
    !Number.isFinite(az) ||
    !Number.isFinite(hr) ||
    !Number.isFinite(deg) ||
    !isValidTint(tint)
  ) {
    return NIGHT_RGB;
  }
  const s = (deg * Math.PI) / 180,
    sy = Math.sin(s),
    sx = Math.cos(s),
    azSun = ((hr - 6) * tau) / 24;
  const dusk = cap((sy + 0.13) / 0.24);
  if (dusk === 0) {
    return NIGHT_RGB;
  }
  const turbidity = Object.hasOwn(haze, weather) ? haze[weather] : haze.SUNNY;
  const c = params(turbidity),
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
    return (1 - dusk) * NIGHT_RGB[i] + (dusk * base) / (1 + base);
  });
}

function clearSky(ctx, cw, ch) {
  if (ctx && typeof ctx.clearRect === "function") {
    ctx.clearRect(0, 0, cw, ch);
  }
}

function renderPixels(ctx, cw, ch, hr, deg, w, rgb) {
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
      );
      const off = (y * cw + x) * 4;
      img.data[off] = Math.round(255 * cap(v[0]) ** (1 / 2.2));
      img.data[off + 1] = Math.round(255 * cap(v[1]) ** (1 / 2.2));
      img.data[off + 2] = Math.round(255 * cap(v[2]) ** (1 / 2.2));
      img.data[off + 3] = 255;
    }
  }
  ctx.putImageData(img, 0, 0);
}

export function paint(canvas, row) {
  const ctx = canvas && typeof canvas.getContext === "function"
    ? canvas.getContext("2d")
    : null;
  const cw = canvas ? canvas.width : 0;
  const ch = canvas ? canvas.height : 0;
  if (!Array.isArray(row) || row.length < 8) {
    clearSky(ctx, cw, ch);
    return "天色样本缺失或格式无效";
  }
  const [, hr, deg, rawWeather, wet, r, g, b] = row;
  if (![hr, deg, wet, r, g, b].every(Number.isFinite)) {
    clearSky(ctx, cw, ch);
    return "天色样本包含无效数值";
  }
  const w =
    typeof rawWeather === "string" && rawWeather.length > 0
      ? rawWeather
      : "SUNNY";
  if (ctx && cw > 0 && ch > 0) {
    renderPixels(ctx, cw, ch, hr, deg, w, [r, g, b]);
  }
  const label = Object.hasOwn(chinese, w) ? chinese[w] : w;
  return (
    hr.toFixed(2) +
    " 时 · " +
    label +
    " · 太阳 " +
    deg.toFixed(1) +
    "° · 地面湿度 " +
    wet.toFixed(2)
  );
}
