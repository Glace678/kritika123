/* 【模块职责】用 30 帧实测工坊时序做八帧滚动预测，限制实际 3D 像素与远景点粒子。
 * 【上游入口与下游输出】尺寸和计时来自已启用的渲染循环；控制量只传当前工坊。
 * 【线程模型与不变量】GPU 异步查询有界，不把 rAF、解码或 CPU 伪报为 GPU。
 * 【安全修改指南】默认关、截图不参与；保持原输出画布/UI 大小和低分辨率手动档。 */
import {ParticleTiles, fillSparks} from '/zenith-particle-tiles.js';

const WINDOW = 30;
const HORIZON = 8;
const ACTUATE_EVERY = 4;
const STEPS = [.60, .67, .74, .81, .88, .94, 1];
const CLOSE = 96;
const FAR = 768;

function clamp(n, floor, ceiling) {
  return Math.min(ceiling, Math.max(floor, n));
}

function timeOK(ms) {
  return Number.isFinite(ms) && ms >= 0 && ms <= 240;
}

function intervalOK(ms) {
  // The animation loop was active; exclude long suspension gaps, not ordinary missed refreshes.
  return Number.isFinite(ms) && ms > 0 && ms <= 1000;
}

function average(samples) {
  if (!samples.length) {
    return null;
  }
  return samples.reduce((sum, n) => sum + n, 0) / samples.length;
}

function effort(scale, particles) {
  return .28 + .61 * scale * scale + .11 * particles;
}

function sampleMean(frames, key, start, end) {
  const valid = key === "interval" ? intervalOK : timeOK;
  return average(frames.slice(start, end)
    .filter(frame => valid(frame[key]))
    .map(frame => frame[key] / effort(frame.scale, frame.density)));
}

function forecasts(frames, key) {
  const defaults = sampleMean(frames, key, 0, WINDOW);
  if (defaults === null) {
    return null;
  }
  const mid = sampleMean(frames, key, 18, 24) ?? defaults;
  const last = sampleMean(frames, key, 24, 30) ?? mid;
  const previous = sampleMean(frames, key, 12, 18) ?? mid;
  const slope = clamp((last - mid) / 6, -1.5, 1.5);
  const curvature = clamp((last - 2 * mid + previous) / 36, -.12, .12);
  return Array.from({length: HORIZON}, (_, j) => clamp(
    last + slope * (j + 1) + .5 * curvature * (j + 1) ** 2, 0, 240));
}

function frameForecast(frames, allowFrameInterval) {
  const cpu = forecasts(frames, 'cpu');
  const gpuCount = frames.filter(frame => timeOK(frame.gpu)).length;
  const gpu = gpuCount >= 8 ? forecasts(frames, 'gpu') : null;
  if (gpu) {
    return {cost: cpu.map((ms, i) => Math.max(ms, gpu[i])), label: 'CPU + 已读 GPU 查询', gpuCount};
  }
  const intervalCount = frames.filter(frame => intervalOK(frame.interval)).length;
  if (allowFrameInterval && intervalCount >= 24) {
    return {cost: forecasts(frames, 'interval'), label: '实际浏览器帧间隔；不是 GPU 用时', gpuCount};
  }
  return {cost: cpu, label: 'CPU 提交耗时；无可用 GPU 样本', gpuCount};
}

function stageCost(scale, previous, estimate, budget, sparks) {
  const density = sparks ? scale : 0;
  const overload = Math.max(0, (estimate * effort(scale, density) - budget) / budget);
  // Quality and slew terms remain explicit rather than blindly following load.
  return 12 * overload * overload + .12 * (1 - scale) ** 2 + .45 * (previous - scale) ** 2;
}

function bestStep(levels, from, time, cost, future, target, sparks) {
  let choice = from;
  let score = Infinity;
  for (let i = 0; i < levels.length; ++i) {
    if (Math.abs(i - from) > 1 || (time % ACTUATE_EVERY !== 0 && i !== from)) {
      continue;
    }
    const next = stageCost(levels[i], levels[from], cost, target, sparks) + future[i];
    if (next < score || (next === score && i > choice)) {
      score = next;
      choice = i;
    }
  }
  return {score, choice};
}

function solve(levels, previous, forecast, target, sparks) {
  let future = levels.map(() => 0);
  let decisions = [];
  for (let t = HORIZON - 1; t >= 0; --t) {
    const stage = levels.map((_, from) => bestStep(levels, from, t, forecast[t], future, target, sparks));
    future = stage.map(entry => entry.score);
    decisions = stage.map(entry => entry.choice);
  }
  const from = levels.findIndex(value => value >= previous);
  return levels[decisions[Math.max(0, from)]];
}

export class FrameMpc {
  constructor() {
    this.reset();
  }

  reset() {
    this.samples = [];
    this.count = 0;
    this.scale = 1;
    this.source = '等待 30 帧实际渲染';
    this.gpuCount = 0;
  }

  record(frame) {
    if (!timeOK(frame.cpu) || !Number.isFinite(frame.scale) || frame.scale <= 0 || frame.scale > 1 ||
      !Number.isFinite(frame.density) || frame.density < 0 || frame.density > 1) {
      return;
    }
    this.samples.push(frame);
    if (this.samples.length > WINDOW) {
      this.samples.shift();
    }
    this.count++;
  }

  plan(ceiling, budget, sparks = true, allowFrameInterval = false) {
    const max = clamp(ceiling, .6, 1);
    this.scale = Math.min(this.scale, max);
    if (this.samples.length === WINDOW && this.count % ACTUATE_EVERY === 0) {
      const levels = STEPS.filter(s => s < max);
      levels.push(max);
      const forecast = frameForecast(this.samples, allowFrameInterval);
      this.source = forecast.label;
      this.gpuCount = forecast.gpuCount;
      this.scale = solve(levels, this.scale, forecast.cost, clamp(budget, 8, 34), sparks);
    }
    return {scale: this.scale, density: sparks ? this.scale : 0, sparks,
      frames: this.samples.length, source: this.source,
      gpuCount: this.gpuCount};
  }
}

export class PreviewGpuTime {
  constructor(gl) {
    this.gl = gl;
    this.ext = gl.getExtension('EXT_disjoint_timer_query_webgl2');
    this.queued = [];
  }

  begin() {
    if (!this.ext || this.queued.length >= 6 || this.gl.isContextLost()) {
      return null;
    }
    const gl = this.gl;
    const query = gl.createQuery();
    if (query) {
      gl.beginQuery(this.ext.TIME_ELAPSED_EXT, query);
    }
    return query;
  }

  finish(query, sample) {
    if (query) {
      this.gl.endQuery(this.ext.TIME_ELAPSED_EXT);
      this.queued.push({query, sample});
    }
  }

  poll() {
    if (!this.ext || !this.queued.length) {
      return;
    }
    const gl = this.gl;
    if (gl.getParameter(this.ext.GPU_DISJOINT_EXT)) {
      for (const entry of this.queued) {
        entry.sample.gpu = null;
      }
      this.reset();
      return true;
    }
    while (this.queued.length) {
      const entry = this.queued[0];
      if (!gl.getQueryParameter(entry.query, gl.QUERY_RESULT_AVAILABLE)) {
        break;
      }
      const ms = gl.getQueryParameter(entry.query, gl.QUERY_RESULT) / 1e6;
      entry.sample.gpu = timeOK(ms) ? ms : null;
      gl.deleteQuery(entry.query);
      this.queued.shift();
    }
  }

  reset() {
    for (const entry of this.queued) {
      this.gl.deleteQuery(entry.query);
    }
    this.queued.length = 0;
  }
}

const SPARK_VERTEX = `#version 300 es
layout(location=0) in vec3 point;
uniform float seconds;
uniform float pixels;
out float light;
void main(){
  float cycle = fract(point.y + seconds * 0.19 + point.z * 0.4);
  light = 0.35 + 0.65 * cycle;
  gl_PointSize = max(1.0, pixels * (1.5 + cycle * 3.0));
  gl_Position = vec4(point.x + 0.033 * sin(seconds + point.z * 19.0),
      cycle * 1.85 - 0.925, point.z, 1.0);
}`;
const SPARK_FRAGMENT = `#version 300 es
precision highp float;
in float light;
out vec4 color;
void main(){
  vec2 p = 2.0 * gl_PointCoord - 1.0;
  if(dot(p,p) > 1.0) discard;
  color = vec4(0.14 + 0.46 * light, 0.11 + 0.23 * light, 0.07, 1.0);
}`;

function authoredSparks() {
  const values = new Float32Array(3 * (CLOSE + FAR));
  for (let i = 0; i < CLOSE + FAR; ++i) {
    const phase = (i * .6180339887498949) % 1;
    values[3 * i] = (phase - .5) * 1.9;
    values[3 * i + 1] = (i * .4142135623730950) % 1;
    values[3 * i + 2] = .63 + .25 * ((i * .7320508075688772) % 1);
    if (i < CLOSE) {
      values[3 * i + 2] -= .64;
    }
  }
  return values;
}

export class PreviewSparks {
  constructor(gl, compile) {
    this.gl = gl;
    this.program = compile(gl, SPARK_VERTEX, SPARK_FRAGMENT);
    this.vao = gl.createVertexArray();
    this.vbo = gl.createBuffer();
    this.seconds = gl.getUniformLocation(this.program, 'seconds');
    this.pixels = gl.getUniformLocation(this.program, 'pixels');
    this.positions = authoredSparks();
    this.visible = new Float32Array(this.positions.length);
    this.tiles = new ParticleTiles();
    gl.bindVertexArray(this.vao);
    gl.bindBuffer(gl.ARRAY_BUFFER, this.vbo);
    gl.bufferData(gl.ARRAY_BUFFER, this.visible.byteLength, gl.DYNAMIC_DRAW);
    gl.enableVertexAttribArray(0);
    gl.vertexAttribPointer(0, 3, gl.FLOAT, false, 0, 0);
  }

  draw(seconds, scale, density, width, height) {
    const gl = this.gl;
    const plannedFar = Math.round(FAR * clamp(density, .6, 1));
    const accepted = fillSparks(this.tiles, this.positions, this.visible, CLOSE, plannedFar, seconds,
      scale, width, height);
    gl.bindVertexArray(this.vao);
    gl.bindBuffer(gl.ARRAY_BUFFER, this.vbo);
    gl.bufferSubData(gl.ARRAY_BUFFER, 0, this.visible, 0, 3 * accepted.count);
    gl.useProgram(this.program);
    gl.uniform1f(this.seconds, seconds);
    gl.uniform1f(this.pixels, scale);
    gl.drawArrays(gl.POINTS, 0, accepted.count);
    return {near: CLOSE, far: accepted.count - CLOSE, plannedFar, estimatedTileLayers: accepted.layers};
  }
}

export class PreviewFrameLoop {
  constructor(gl, service) {
    this.gl = gl;
    this.service = service;
    this.controller = new FrameMpc();
    this.clock = null;
    this.request = null;
    this.plan = null;
    this.previous = null;
    this.intervalMode = false;
    this.tick = this.tick.bind(this);
  }

  sync() {
    const config = this.service.options();
    if (!config) {
      this.stop();
    } else if (this.request === null) {
      this.request = requestAnimationFrame(this.tick);
    }
  }

  stop() {
    if (this.request !== null) {
      cancelAnimationFrame(this.request);
    }
    this.request = null;
    this.plan = null;
    this.previous = null;
    this.controller.reset();
    this.clock?.reset();
    this.service.report(null);
  }

  tick(now) {
    this.request = null;
    const config = this.service.options();
    if (!config || this.gl.isContextLost()) {
      this.stop();
      return;
    }
    this.render(now, config);
    this.sync();
  }

  observePrevious(now, enabled) {
    const previous = this.previous;
    if (enabled && previous) {
      const interval = now - previous.now;
      if (intervalOK(interval)) {
        previous.sample.interval = interval;
      }
    }
    this.previous = null;
    return previous?.sample.interval ?? null;
  }

  render(now, config) {
    this.clock ??= new PreviewGpuTime(this.gl);
    if (this.clock.poll()) {
      for (const sample of this.controller.samples) {
        sample.gpu = null;
      }
    }
    if (this.intervalMode !== config.allowFrameInterval || (this.plan && this.plan.sparks !== config.sparks)) {
      this.previous = null;
      this.intervalMode = config.allowFrameInterval;
      this.controller.reset();
      this.clock.reset();
    }
    const interval = this.observePrevious(now, config.allowFrameInterval);
    this.plan = this.controller.plan(config.ceiling, config.budget, config.sparks, config.allowFrameInterval);
    this.plan.seconds = (now % 3600000) / 1000;
    const sample = {cpu: 0, gpu: null, interval: null, scale: this.plan.scale, density: this.plan.density};
    const query = this.clock.begin();
    const before = performance.now();
    let rendered = null;
    try {
      rendered = this.service.draw();
    } finally {
      sample.cpu = Math.min(240, performance.now() - before);
      this.clock.finish(query, sample);
    }
    if (rendered) {
      sample.density = rendered.far / FAR;
      sample.scale = rendered.actualScale;
      this.controller.record(sample);
      this.previous = {now, sample};
      this.service.report({...this.plan, particles: rendered, cpu: sample.cpu, interval});
    }
  }
}
