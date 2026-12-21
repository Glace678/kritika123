/* 【模块职责】从实录速度和相对观察方向生成有界的微呼吸、脉率与 SO(3) 视线。
 * 【上游入口与下游输出】严格 60Hz 原生帧驱动；输出自写胸/头表现层，不是角色权威骨骼。
 * 【线程模型与不变量】固定 Tick 纯计算，无随机、墙钟、存档或传回碰撞系统。
 * 【安全修改指南】逐帧战斗权重必须精确为 0；两种状态均保留原始位置和速度不变。 */
const DT = 1 / 60;
const TAU = 2 * Math.PI;
const MAX_GAZE = 14 * Math.PI / 180;
const MAX_BREATH = .037;
const MAX_PITCH = Math.PI / 20;
const STOP_FREQUENCY = 11;
const STOP_DECAY = Math.exp(-DT * STOP_FREQUENCY);
const Q0 = [1, 0, 0, 0];

function bound(x, floor, cap) {
  return Math.max(floor, Math.min(cap, x));
}

function dot(a, b) {
  return a.reduce((sum, value, index) => sum + value * b[index], 0);
}

function normalized(vector) {
  const radius = Math.hypot(...vector);
  return vector.map(x => x / radius);
}

function ease(current, target, seconds) {
  return target + (current - target) * Math.exp(-DT / seconds);
}

function slerp(first, second, fraction) {
  let cosine = dot(first, second);
  let next = second;
  if (cosine < 0) {
    cosine = -cosine;
    next = second.map(value => -value);
  }
  const angle = Math.acos(bound(cosine, 0, 1));
  if (angle < 1e-7) {
    return normalized(first.map((value, i) => (1 - fraction) * value + fraction * next[i]));
  }
  const denominator = Math.sin(angle);
  const a = Math.sin((1 - fraction) * angle) / denominator;
  const b = Math.sin(fraction * angle) / denominator;
  return normalized(first.map((value, i) => a * value + b * next[i]));
}

export function yawRotate(yaw, point) {
  const [x, y, z] = point;
  const cos = Math.cos(yaw);
  const sin = Math.sin(yaw);
  return [cos * x + sin * z, y, -sin * x + cos * z];
}

function fromTarget(relative, heading) {
  const vector = yawRotate(-heading, relative);
  if (Math.hypot(...vector) < .02) {
    return Q0;
  }
  const unit = normalized(vector);
  const half = .5 * Math.min(MAX_GAZE, Math.acos(bound(unit[2], -1, 1)));
  const crossLength = Math.hypot(unit[0], unit[1]);
  if (crossLength < 1e-8) {
    return [Math.cos(half), 0, Math.sin(half), 0];
  }
  const radius = Math.sin(half) / crossLength;
  return [Math.cos(half), -unit[1] * radius, unit[0] * radius, 0];
}

function state() {
  return {heart: 64, pulse: 0, respiration: 0, effort: 0, heading: 0, q: Q0};
}

function advance(actor, target, prior) {
  const speed = Math.hypot(actor.velocity[0], actor.velocity[2]);
  const heading = speed > .15 ? Math.atan2(actor.velocity[0], actor.velocity[2]) : prior.heading;
  const desired = bound(speed / 8, 0, 1);
  const effort = ease(prior.effort, desired, desired > prior.effort ? .34 : 1.25);
  const heart = ease(prior.heart, 64 + 92 * effort, desired > prior.effort ? .38 : 1.90);
  const pulse = (prior.pulse + TAU * heart * DT / 60) % TAU;
  const respiration = (prior.respiration + TAU * (.22 + .20 * effort) * DT) % TAU;
  const relative = target.position.map((n, i) => n - actor.position[i]);
  const goal = fromTarget(relative, heading);
  const q = slerp(prior.q, goal, 1 - Math.exp(-DT / .24));
  return {heart, pulse, respiration, effort, heading, q};
}

function stopState() {
  return {pitch: 0, rate: 0, speed: null};
}

function braking(actor, prior) {
  if (actor.combat) {
    return stopState();
  }
  const speed = Math.hypot(actor.velocity[0], actor.velocity[2]);
  const excess = prior.speed === null ? 0 : Math.max(0, prior.speed - speed);
  const goal = bound(excess / DT / 30, 0, 1) * MAX_PITCH;
  // Exact critically damped step for a target held during this accepted 60 Hz interval.
  const error = prior.pitch - goal;
  const drift = prior.rate + STOP_FREQUENCY * error;
  const pitch = bound(goal + STOP_DECAY * (error + DT * drift), 0, MAX_PITCH);
  const rate = STOP_DECAY * (prior.rate - STOP_FREQUENCY * DT * drift);
  return {pitch, rate, speed};
}

export function pitchRotate(angle, point) {
  const [x, y, z] = point;
  const c = Math.cos(angle), s = Math.sin(angle);
  return [x, c * y - s * z, s * y + c * z];
}

export function buildTrack(frames) {
  let memory = [state(), state()];
  let stops = [stopState(), stopState()];
  return frames.map(frame => {
    memory = frame.actors.map((actor, i) => advance(actor, frame.actors[1 - i], memory[i]));
    stops = frame.actors.map((actor, i) => braking(actor, stops[i]));
    return memory.map((item, i) => {
      const swell = .022 + .010 * item.effort;
      const pulse = .004 * Math.sin(item.pulse);
      const breath = bound(swell * Math.sin(item.respiration) + pulse, -MAX_BREATH, MAX_BREATH);
      return {heading: item.heading, heart: item.heart, breath, q: item.q, stopPitch: stops[i].pitch,
        combat: frame.actors[i].combat};
    });
  });
}

export function visual(actor, frame, enabled, brakingOn = false) {
  const weight = enabled && !actor.combat ? 1 : 0;
  return {position: actor.position, heading: frame.heading, weight, heart: frame.heart,
    breath: weight ? frame.breath : 0,
    q: weight ? frame.q : Q0,
    stopPitch: brakingOn && !actor.combat ? frame.stopPitch : 0};
}

export function rotated(q, vector) {
  // Quaternion-vector multiplication with unit q preserves a rigid gaze direction.
  const [w, x, y, z] = q;
  const [a, b, c] = vector;
  const cross1 = [y * c - z * b, z * a - x * c, x * b - y * a];
  const cross2 = [y * cross1[2] - z * cross1[1], z * cross1[0] - x * cross1[2], x * cross1[1] - y * cross1[0]];
  return vector.map((n, i) => n + 2 * (w * cross1[i] + cross2[i]));
}
