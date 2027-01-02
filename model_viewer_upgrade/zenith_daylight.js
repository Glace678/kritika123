/* 【模块职责】计算本地观察室的连续日照及夜灯，给真实 WebGL 预览提交统一参数。
 * 【上游入口与下游输出】输入游戏日分钟数，输出天空色、主光和暖灯线性 RGB。
 * 【线程模型与不变量】纯周期函数；跨日不跳，低于地平线不把 Perez 日照冒充夜空。
 * 【安全修改指南】光度与显示曝光分离。改系数或清屏后，复跑一天全域和两条 WebGL 路径。 */
'use strict';
import {PLANCKIAN_CURVE} from '/zenith-planck-curve.js';
import {createPlanckEstimate} from '/zenith-planck.js';

let estimateZenithCct;

// Preetham, Shirley and Smits, SIGGRAPH 1999, Appendix A.2 (Y, x, y).
const COEFFICIENTS = [
  [[.1787, -1.4630], [-.3554, .4275], [-.0227, 5.3251], [.1206, -2.5771], [-.0670, .3703]],
  [[-.0193, -.2592], [-.0665, .0008], [-.0004, .2125], [-.0641, -.8989], [-.0033, .0452]],
  [[-.0167, -.2608], [-.0950, .0092], [-.0079, .2102], [-.0441, -1.6537], [-.0109, .0529]],
];
const ZENITH_X = [
  [.00166, -.00375, .00209, 0],
  [-.02903, .06377, -.03202, .00394],
  [.11693, -.21196, .06052, .25885]
];
const ZENITH_Y = [
  [.00275, -.00610, .00317, 0],
  [-.04214, .08970, -.04153, .00516],
  [.15346, -.26756, .06669, .26688]
];
const TURBIDITY = 2.6;
const DISTRIBUTION = COEFFICIENTS.map(row => row.map(([scale, offset]) => scale * TURBIDITY + offset));
const CHANNELS = [610, 550, 460];
const NIGHT = [.022, .035, .074];
const LATITUDE = Math.PI / 6;
const DAY = 1440;
const LAMP_TEMPERATURE = 2700;
const LAMP = spectralRatio(LAMP_TEMPERATURE);

function unit(x) {
  return Math.min(1, Math.max(0, x));
}

function smooth(lo, hi, v) {
  const x = unit((v - lo) / (hi - lo));
  return x * x * x * (10 + x * (-15 + 6 * x));
}

function spectralRatio(kelvin) {
  const response = nm => 1 / (Math.pow(nm, 5) * Math.expm1(14387768.77 / (nm * kelvin)));
  return CHANNELS.map(nm => response(nm) / response(610));
}

function polynomial(row, theta) {
  return row.reduce((value, term) => value * theta + term, 0);
}

function chromaticity(table, theta) {
  return polynomial(table[0], theta) * TURBIDITY * TURBIDITY +
    polynomial(table[1], theta) * TURBIDITY + polynomial(table[2], theta);
}

function distribution([a, b, c, d, e], cosine, gamma) {
  // At the horizon exp(B / cos(theta)) has limit 0 (all fitted B are negative).
  const slope = Math.exp(b / Math.max(cosine, 1e-9));
  return (1 + a * slope) * (1 + c * Math.exp(d * gamma) + e * Math.cos(gamma) ** 2);
}

function daylightCoordinates(theta, cosine, gamma) {
  const chi = (4 / 9 - TURBIDITY / 120) * (Math.PI - 2 * theta);
  const absoluteY = (4.0453 * TURBIDITY - 4.9710) * Math.tan(chi) - .2155 * TURBIDITY + 2.4192;
  const zenith = [absoluteY, chromaticity(ZENITH_X, theta), chromaticity(ZENITH_Y, theta)];
  return DISTRIBUTION.map((weights, i) => zenith[i] *
    distribution(weights, cosine, gamma) / distribution(weights, 1, theta));
}

function linearRgb([luminance, x, y]) {
  const X = x * luminance / y;
  const Z = (1 - x - y) * luminance / y;
  return [3.2406 * X - 1.5372 * luminance - .4986 * Z,
    -.9689 * X + 1.8758 * luminance + .0415 * Z,
    .0557 * X - .2040 * luminance + 1.0570 * Z];
}

function solarPose(minute) {
  const time = ((minute % DAY) + DAY) % DAY;
  const angle = (time - DAY / 2) * 2 * Math.PI / DAY;
  const level = Math.cos(angle);
  const height = Math.cos(LATITUDE) * level;
  const east = -Math.sin(angle);
  const north = -Math.sin(LATITUDE) * level;
  // Smooth horizon extension for twilight; separate twilight weights take the day model to zero.
  const upper = Math.asin(.5 * (height + Math.hypot(height, .015)));
  const theta = Math.PI / 2 - upper;
  const flat = Math.cos(upper) / Math.hypot(east, north);
  const direction = [east * flat, Math.sin(upper), north * flat];
  return {height, theta, direction};
}

function sunColor(effectiveHeight, fraction) {
  const mass = 1 / Math.hypot(effectiveHeight, .085);
  const strength = fraction * .94;
  return CHANNELS.map(nm => {
    const wavelength = nm / 1000;
    const rayleigh = .008735 * wavelength ** -4.08;
    const mie = (.04608 * TURBIDITY - .04586) * wavelength ** -1.3;
    return strength * Math.exp(-(rayleigh + mie) * mass);
  });
}

function lookSky(theta, direction, y, z) {
  const gamma = Math.acos(Math.min(1, Math.max(-1, y * direction[1] + z * direction[2])));
  return daylightCoordinates(theta, y, gamma);
}

export function daylight(minute) {
  if (!Number.isFinite(minute)) {
    throw RangeError('时刻必须是有限分钟数。');
  }
  const {height, theta, direction} = solarPose(minute);
  const fraction = smooth(-.11, .12, height);
  const lampWeight = 1 - smooth(-.18, -.05, height);
  const skyRaw = lookSky(theta, direction, 1, 0);
  const fogRaw = lookSky(theta, direction, .2, Math.sqrt(.96));
  const previewColor = raw => linearRgb(raw).map((component, i) =>
    (1 - fraction) * NIGHT[i] + fraction * Math.max(0, component) / (12 + Math.max(0, component)));
  const sky = previewColor(skyRaw);
  const fog = previewColor(fogRaw);
  const sun = sunColor(direction[1], smooth(0, .22, height));
  const lamp = LAMP.map(component => lampWeight * .43 * component);
  return {sky, fog, sun, lamp, direction, lampWeight, lampKelvin: LAMP_TEMPERATURE,
    skyY: fraction * skyRaw[0], chromaticity: skyRaw.slice(1), height};
}

// Perez field integral, not the exposed/camera RGB. The simulation's Y is in kcd/m².
function diffuseHemisphere(theta, source, rings, slices) {
  const chi = (4 / 9 - TURBIDITY / 120) * (Math.PI - 2 * theta);
  const absoluteY = (4.0453 * TURBIDITY - 4.9710) * Math.tan(chi) - .2155 * TURBIDITY + 2.4192;
  const [a, b, c, d, e] = DISTRIBUTION[0];
  const zenithDistY = distribution(DISTRIBUTION[0], 1, theta);
  let sum = 0;
  for (let ring = 0; ring < rings; ++ring) {
    const y = (ring + .5) / rings;
    const horizon = Math.sqrt(1 - y * y);
    const ringFactor = 1 + a * Math.exp(b / Math.max(y, 1e-9));
    for (let sector = 0; sector < slices; ++sector) {
      const angle = 2 * Math.PI * (sector + .5) / slices;
      const x = horizon * Math.cos(angle);
      const z = horizon * Math.sin(angle);
      const dot = x * source[0] + y * source[1] + z * source[2];
      const gamma = Math.acos(Math.min(1, Math.max(-1, dot)));
      const distY = ringFactor * (1 + c * Math.exp(d * gamma) + e * Math.cos(gamma) ** 2);
      const luminance = absoluteY * distY / zenithDistY;
      sum += Math.max(0, luminance) * y;
    }
  }
  return 1000 * sum * (2 * Math.PI / (rings * slices));
}

function zenithCctWhenLit(x, y, weight) {
  if (weight === 0) {
    return {kelvin: null, uvDistance: null};
  }
  estimateZenithCct ??= createPlanckEstimate(PLANCKIAN_CURVE);
  return estimateZenithCct(x, y);
}

export function photometry(minute, rings = 16, slices = 48) {
  if (!Number.isFinite(minute) || !Number.isInteger(rings) || !Number.isInteger(slices)
      || rings < 4 || rings > 128 || slices < 8 || slices > 384) {
    throw RangeError('光度采样范围有误。');
  }
  const {height, theta, direction} = solarPose(minute);
  const sunlight = smooth(-.11, .12, height);
  const diffuseLux = sunlight === 0 ? 0 : sunlight * diffuseHemisphere(theta, direction, rings, slices);
  const [x, y] = lookSky(theta, direction, 1, 0).slice(1);
  const chroma = zenithCctWhenLit(x, y, sunlight);
  return {diffuseLux, zenithXY: [x, y], zenithCctKelvin: chroma.kelvin,
    zenithUvDistance: chroma.uvDistance, lampKelvin: LAMP_TEMPERATURE};
}

export const DAYLIGHT_UNIFORMS = [
  'useDaylight', 'skyColor', 'sunColor', 'sunDirection', 'lampColor', 'photoLights'
];
export const DAYLIGHT_SHADER = `
uniform bool useDaylight;
uniform vec3 skyColor;
uniform vec3 sunColor;
uniform vec3 sunDirection;
uniform vec3 lampColor;
uniform vec3 photoLights;
vec3 studioLight(vec3 normal) {
  float key = .22 + .78 * max(0., dot(normal, normalize(vec3(-.54,.66,.51))));
  float rim = pow(max(0., dot(normal, normalize(vec3(.73,.44,-.53)))),2.);
  float catchLight = pow(max(0., dot(normal, normalize(vec3(.12,.18,.97)))),4.);
  return photoLights.x * key * vec3(.7,.59,.48) + photoLights.y * rim * vec3(.45,.62,.86)
    + photoLights.z * catchLight * vec3(.52,.59,.65);
}
vec3 daylightLight(vec3 original) {
  return useDaylight ? sunDirection : original;
}
vec3 daylightSurface(vec3 surface, vec3 normal) {
  vec3 extras = studioLight(normal);
  if (!useDaylight) {
    return surface * (vec3(1.) + extras);
  }
  float skyFacing = .62 + .38 * max(0.0, normal.y);
  float sunFacing = max(0.0, dot(normal, sunDirection));
  float lampFacing = .18 + .82 * max(0.0, dot(normal, normalize(vec3(.41,-.19,.89))));
  return surface * (skyColor * skyFacing + sunColor * sunFacing + lampColor * lampFacing + extras);
}
`;
