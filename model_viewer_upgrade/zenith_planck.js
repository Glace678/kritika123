// 【模块职责】在只读 CIE/Planck 轨迹拟合上找天顶色度的最近点。
// 【上游入口与下游输出】接收受审的升阶 Chebyshev u,v 系数；输出连续温度或不适用与轨迹距离。
// 【线程模型与不变量】纯函数；不在运行时取原色度表，不泄露模型资产或联网。
// 【安全修改指南】拟合不能替代标准定义；超出温域、偏离过远和绝对黑夜不能猜值。

const RANGE_INVERSE = [1000 / 100000, 1000 / 1667];
const CIE_SHA = 'fa663e3535a7e0763a745993a1f0a192eb0275ac46ad2d1befd7626841e713c1';
const SEARCH_BINS = 64;
const PROJECT_SCOPE_UV = .01;

function assertFit(fit) {
  if (fit.inverseKelvinMin !== RANGE_INVERSE[0] || fit.inverseKelvinMax !== RANGE_INVERSE[1]
      || fit.cieSha256 !== CIE_SHA || ![fit.u, fit.v].every(validAxis)) {
    throw new RangeError('Planck 轨迹拟合不匹配');
  }
}

function validAxis(axis) {
  return Array.isArray(axis) && axis.length === 25 && axis.every(Number.isFinite);
}

// Values and derivative in the normalized reciprocal-temperature coordinate.
function chebyshev(axis, x) {
  let older = 1;
  let old = x;
  let olderSlope = 0;
  let oldSlope = 1;
  let value = axis[0] + axis[1] * x;
  let slope = axis[1];
  for (let index = 2; index < axis.length; ++index) {
    const next = 2 * x * old - older;
    const nextSlope = 2 * old + 2 * x * oldSlope - olderSlope;
    value += axis[index] * next;
    slope += axis[index] * nextSlope;
    older = old;
    old = next;
    olderSlope = oldSlope;
    oldSlope = nextSlope;
  }
  return [value, slope];
}

function sample(at, uv, axes) {
  const [u, du] = chebyshev(axes.u, at);
  const [v, dv] = chebyshev(axes.v, at);
  const dx = u - uv[0];
  const dy = v - uv[1];
  return {at, distance: dx * dx + dy * dy, slope: dx * du + dy * dv};
}

function stationary(before, after, uv, axes) {
  let low = before.at;
  let high = after.at;
  // Root is bracketed by the derivative sign and refined without a grid CCT jump.
  for (let index = 0; index < 45; ++index) {
    const middle = (low + high) / 2;
    if (sample(middle, uv, axes).slope < 0) {
      low = middle;
    } else {
      high = middle;
    }
  }
  return sample((low + high) / 2, uv, axes);
}

function closest(uv, axes) {
  let prior = sample(-1, uv, axes);
  let best = prior;
  for (let index = 1; index <= SEARCH_BINS; ++index) {
    const item = sample(-1 + 2 * index / SEARCH_BINS, uv, axes);
    if (prior.slope < 0 && item.slope >= 0) {
      const root = stationary(prior, item, uv, axes);
      if (root.distance < best.distance) {
        best = root;
      }
    }
    if (item.distance < best.distance) {
      best = item;
    }
    prior = item;
  }
  return best;
}

function toUv(x, y) {
  const den = 3 - 2 * x + 12 * y;
  if (!Number.isFinite(x) || !Number.isFinite(y) || x < 0 || y <= 0 || x + y > 1 || den <= 0) {
    return null;
  }
  return [4 * x / den, 6 * y / den];
}

function temperature(at) {
  const [low, high] = RANGE_INVERSE;
  return 1000 / (low + (at + 1) / 2 * (high - low));
}

export function createPlanckEstimate(fit) {
  assertFit(fit);
  const axes = {u: Object.freeze([...fit.u]), v: Object.freeze([...fit.v])};
  return (x, y) => {
    const target = toUv(x, y);
    if (!target) {
      return {kelvin: null, uvDistance: null};
    }
    const root = closest(target, axes);
    const uvDistance = Math.sqrt(root.distance);
    const accepted = Math.abs(root.at) < 1 && uvDistance <= PROJECT_SCOPE_UV;
    return {kelvin: accepted ? temperature(root.at) : null, uvDistance};
  };
}
