// 【模块职责】在本地工坊演示原创双骨蒙皮与独立背物局部枢轴的急停余振。
// 【上游入口与下游输出】按钮传入运动状态，解析弹簧更新 WebGL 可见顶点。
// 【线程模型与不变量】只在浏览器本地绘制；不访问或改写任何游戏文件。
// 【安全修改指南】未知骨或挂点必须拒绝，不把原创模型当作原版接线。
import {compileProgram} from '/zenith-optics.js';

const MATRIX_EPSILON = 1e-6;
const AFFINE_EPSILON = 1e-5;
const MAX_TRANSLATION = 1e6;
const MAX_DAMPING = 1 - 1e-6;
const IDENTITY_MAT4 = new Float32Array([
  1, 0, 0, 0,
  0, 1, 0, 0,
  0, 0, 1, 0,
  0, 0, 0, 1,
]);
const IDENTITY_MAT3 = new Float32Array([
  1, 0, 0,
  0, 1, 0,
  0, 0, 1,
]);

function isFloat32Finite(value) {
  return typeof value === 'number' && Number.isFinite(value) && Number.isFinite(Math.fround(value));
}

function finiteOrZero(value) {
  return typeof value === 'number' && Number.isFinite(value) ? value : 0;
}

function det3x3(m0, m1, m2, m4, m5, m6, m8, m9, m10) {
  return m0 * (m5 * m10 - m6 * m9)
    - m4 * (m1 * m10 - m2 * m9)
    + m8 * (m1 * m6 - m2 * m5);
}

function resolveMode(mode) {
  if (mode === undefined || mode === 'cull') {
    return 'cull';
  }
  if (mode === 'identity') {
    return 'identity';
  }
  throw new RangeError('不支持的消毒模式: ' + String(mode));
}

function isValidMat4At(src, offset, maxTranslation, epsilon, affineEpsilon) {
  for (let i = 0; i < 16; i += 1) {
    if (!isFloat32Finite(src[offset + i])) {
      return false;
    }
  }
  if (Math.abs(src[offset + 12]) > maxTranslation ||
      Math.abs(src[offset + 13]) > maxTranslation ||
      Math.abs(src[offset + 14]) > maxTranslation) {
    return false;
  }
  if (Math.abs(src[offset + 3]) > affineEpsilon ||
      Math.abs(src[offset + 7]) > affineEpsilon ||
      Math.abs(src[offset + 11]) > affineEpsilon ||
      Math.abs(src[offset + 15] - 1) > affineEpsilon) {
    return false;
  }
  const det = det3x3(
    src[offset], src[offset + 1], src[offset + 2],
    src[offset + 4], src[offset + 5], src[offset + 6],
    src[offset + 8], src[offset + 9], src[offset + 10],
  );
  return Number.isFinite(det) && Math.abs(det) > epsilon;
}

function isValidMat3At(src, offset, epsilon) {
  for (let i = 0; i < 9; i += 1) {
    if (!isFloat32Finite(src[offset + i])) {
      return false;
    }
  }
  const det = det3x3(
    src[offset], src[offset + 1], src[offset + 2],
    src[offset + 3], src[offset + 4], src[offset + 5],
    src[offset + 6], src[offset + 7], src[offset + 8],
  );
  return Number.isFinite(det) && Math.abs(det) > epsilon;
}

function copySlice(dst, dstOffset, src, srcOffset, length) {
  for (let i = 0; i < length; i += 1) {
    dst[dstOffset + i] = src[srcOffset + i];
  }
}

export function sanitizeTransformMatrix(matrix, options = {}) {
  const mode = resolveMode(options.mode);
  const maxTranslation = Number.isFinite(options.maxTranslation) ? options.maxTranslation : MAX_TRANSLATION;
  const epsilon = Number.isFinite(options.epsilon) ? options.epsilon : MATRIX_EPSILON;
  const affineEpsilon = Number.isFinite(options.affineEpsilon) ? options.affineEpsilon : AFFINE_EPSILON;
  const hasLength = matrix != null && typeof matrix.length === 'number' && matrix.length >= 16;
  if (hasLength && isValidMat4At(matrix, 0, maxTranslation, epsilon, affineEpsilon)) {
    const out = new Float32Array(16);
    copySlice(out, 0, matrix, 0, 16);
    return {sanitized: out, droppedCount: 0, sanitizedCount: 0};
  }
  if (mode === 'identity') {
    return {sanitized: new Float32Array(IDENTITY_MAT4), droppedCount: 0, sanitizedCount: 1};
  }
  return {sanitized: null, droppedCount: 1, sanitizedCount: 0};
}

export function sanitizeNormalMatrix(matrix, options = {}) {
  const mode = resolveMode(options.mode);
  const epsilon = Number.isFinite(options.epsilon) ? options.epsilon : MATRIX_EPSILON;
  const hasLength = matrix != null && typeof matrix.length === 'number' && matrix.length >= 9;
  if (hasLength && isValidMat3At(matrix, 0, epsilon)) {
    const out = new Float32Array(9);
    copySlice(out, 0, matrix, 0, 9);
    return {sanitized: out, droppedCount: 0, sanitizedCount: 0};
  }
  if (mode === 'identity') {
    return {sanitized: new Float32Array(IDENTITY_MAT3), droppedCount: 0, sanitizedCount: 1};
  }
  return {sanitized: null, droppedCount: 1, sanitizedCount: 0};
}

function normalizeInstanceInput(matrices) {
  if (!matrices || typeof matrices.length !== 'number') {
    return {flat: null, count: 0, trailingDrop: 0};
  }
  if (matrices.length > 0 && Array.isArray(matrices) && typeof matrices[0] !== 'number') {
    const flat = new Array(matrices.length * 16);
    for (let i = 0; i < matrices.length; i += 1) {
      const entry = matrices[i];
      const validEntry = entry != null && typeof entry.length === 'number' && entry.length >= 16;
      for (let j = 0; j < 16; j += 1) {
        flat[i * 16 + j] = validEntry ? entry[j] : Number.NaN;
      }
    }
    return {flat, count: matrices.length, trailingDrop: 0};
  }
  const count = Math.floor(matrices.length / 16);
  const trailingDrop = matrices.length % 16 === 0 ? 0 : 1;
  return {flat: matrices, count, trailingDrop};
}

export function sanitizeInstanceMatrices(matrices, options = {}) {
  const mode = resolveMode(options.mode);
  const maxTranslation = Number.isFinite(options.maxTranslation) ? options.maxTranslation : MAX_TRANSLATION;
  const epsilon = Number.isFinite(options.epsilon) ? options.epsilon : MATRIX_EPSILON;
  const affineEpsilon = Number.isFinite(options.affineEpsilon) ? options.affineEpsilon : AFFINE_EPSILON;
  const {flat, count, trailingDrop} = normalizeInstanceInput(matrices);
  if (!flat || count === 0) {
    return {sanitized: new Float32Array(0), droppedCount: trailingDrop, sanitizedCount: 0};
  }
  const output = new Float32Array(count * 16);
  let writeCount = 0;
  let droppedCount = trailingDrop;
  let sanitizedCount = 0;
  for (let i = 0; i < count; i += 1) {
    const srcOffset = i * 16;
    if (isValidMat4At(flat, srcOffset, maxTranslation, epsilon, affineEpsilon)) {
      copySlice(output, writeCount * 16, flat, srcOffset, 16);
      writeCount += 1;
    } else if (mode === 'identity') {
      output.set(IDENTITY_MAT4, writeCount * 16);
      writeCount += 1;
      sanitizedCount += 1;
    } else {
      droppedCount += 1;
    }
  }
  const sanitized = writeCount === count ? output : output.slice(0, writeCount * 16);
  return {sanitized, droppedCount, sanitizedCount};
}

export function sanitizeVertexBuffer(vertices) {
  if (!vertices || typeof vertices.length !== 'number') {
    return {sanitized: new Float32Array(0), sanitizedCount: 0};
  }
  let dirty = false;
  for (let i = 0; i < vertices.length; i += 1) {
    if (!isFloat32Finite(vertices[i])) {
      dirty = true;
      break;
    }
  }
  if (!dirty && vertices instanceof Float32Array) {
    return {sanitized: vertices, sanitizedCount: 0};
  }
  const out = new Float32Array(vertices.length);
  let sanitizedCount = 0;
  for (let i = 0; i < vertices.length; i += 1) {
    if (isFloat32Finite(vertices[i])) {
      out[i] = vertices[i];
    } else {
      out[i] = 0;
      sanitizedCount += 1;
    }
  }
  return {sanitized: out, sanitizedCount};
}

export function spring(time, speed, rate, damping, initial = 0) {
  const safeTime = Number.isFinite(time) ? Math.max(0, time) : 0;
  const safeSpeed = finiteOrZero(speed);
  const safeInitial = finiteOrZero(initial);
  const safeRate = Number.isFinite(rate) && rate > 0 ? rate : 1;
  let safeDamping = 0;
  if (Number.isFinite(damping)) {
    safeDamping = Math.min(Math.max(damping, 0), MAX_DAMPING);
  }
  const decay = safeRate * safeDamping;
  const frequency = safeRate * Math.sqrt(1 - safeDamping * safeDamping);
  if (!Number.isFinite(frequency) || frequency <= 0) {
    return safeInitial;
  }
  const envelope = Math.exp(-decay * safeTime);
  const sineTerm = (safeSpeed + decay * safeInitial) / frequency;
  const value = envelope * (safeInitial * Math.cos(frequency * safeTime) + sineTerm * Math.sin(frequency * safeTime));
  return Number.isFinite(value) ? value : safeInitial;
}

function rotated(point, pivot, angle) {
  const px = finiteOrZero(point?.[0]);
  const py = finiteOrZero(point?.[1]);
  const vx = finiteOrZero(pivot?.[0]);
  const vy = finiteOrZero(pivot?.[1]);
  const safeAngle = finiteOrZero(angle);
  const dx = px - vx;
  const dy = py - vy;
  return [
    finiteOrZero(vx + dx * Math.cos(safeAngle) - dy * Math.sin(safeAngle)),
    finiteOrZero(vy + dx * Math.sin(safeAngle) + dy * Math.cos(safeAngle)),
  ];
}

const waist = [0, -.12];
const back = [.23, .34];
const lower = [[-.29, -.14], [.20, -.14], [.16, -.73], [-.22, -.73]];
const torso = [[-.36, .44], [.23, .47], [.23, -.20], [-.30, -.20]];
const sword = [[.30, .67], [.38, .61], [.48, -.36], [.40, -.42]];
const quad = [0, 1, 2, 0, 2, 3];

export function skin(point, bones, fraction, angle) {
  if (!Array.isArray(bones) || bones[0] !== 0 || bones[1] !== 1 ||
      fraction < 0 || fraction > 1 || !Number.isFinite(fraction)) {
    throw new Error('未知骨索引或权重');
  }
  const safePoint = [finiteOrZero(point?.[0]), finiteOrZero(point?.[1])];
  const posed = rotated(safePoint, waist, angle);
  return [
    finiteOrZero(safePoint[0] * (1 - fraction) + posed[0] * fraction),
    finiteOrZero(safePoint[1] * (1 - fraction) + posed[1] * fraction),
  ];
}

export function mesh(angle, offset, hasProp) {
  const safeAngle = finiteOrZero(angle);
  const safeOffset = finiteOrZero(offset);
  const output = [];
  const add = (vertices, rgb) => {
    for (const i of quad) {
      output.push(...vertices[i], ...rgb);
    }
  };
  add(lower, [.22, .52, .69]);
  add(torso.map((vertex, i) => skin(vertex, [0, 1], i < 2 ? 1 : .42, safeAngle)), [.43, .78, .91]);
  if (hasProp) {
    const posed = sword.map(point => rotated(rotated(point, back, safeOffset), waist, safeAngle));
    add(posed, [.97, .67, .27]);
  }
  return sanitizeVertexBuffer(output).sanitized;
}

export function renderer(canvas) {
  const gl = canvas.getContext('webgl2', {antialias: false});
  if (!gl) {
    throw new Error('此浏览器未启用 WebGL 2');
  }
  const vertex = `#version 300 es
layout(location = 0) in vec2 point;
layout(location = 1) in vec3 color;
out vec3 shaded;
void main() {
  gl_Position = vec4(point, 0, 1);
  shaded = color;
}`;
  const fragment = `#version 300 es
precision mediump float;
in vec3 shaded;
out vec4 color;
void main() {
  color = vec4(shaded, 1);
}`;
  const program = compileProgram(gl, vertex, fragment);
  gl.useProgram(program);
  gl.bindBuffer(gl.ARRAY_BUFFER, gl.createBuffer());
  gl.enableVertexAttribArray(0);
  gl.enableVertexAttribArray(1);
  gl.vertexAttribPointer(0, 2, gl.FLOAT, false, 20, 0);
  gl.vertexAttribPointer(1, 3, gl.FLOAT, false, 20, 8);
  return vertices => {
    const {sanitized} = sanitizeVertexBuffer(vertices);
    gl.clearColor(.03, .06, .086, 1);
    gl.clear(gl.COLOR_BUFFER_BIT);
    gl.bufferData(gl.ARRAY_BUFFER, sanitized, gl.DYNAMIC_DRAW);
    gl.drawArrays(gl.TRIANGLES, 0, Math.floor(sanitized.length / 5));
  };
}

function start() {
  const by = id => document.getElementById(id);
  const status = by('status');
  const draw = renderer(by('body'));
  let moving = 0;
  let stopped = null;
  const labels = ['静止', '走动', '跑动'];
  const mode = () => {
    status.value = labels[moving];
  };
  function resume(next) {
    moving = next;
    stopped = null;
    mode();
  }
  by('walk').onclick = () => resume(1);
  by('run').onclick = () => resume(2);
  by('stop').onclick = () => {
    if (moving) {
      stopped = {time: performance.now(), speed: moving};
    }
    moving = 0;
    mode();
  };
  by('enabled').onchange = () => {
    stopped = null;
  };
  const tick = now => {
    let lean = 0;
    let prop = 0;
    if (by('enabled').checked) {
      lean = moving * .06;
      if (stopped) {
        const elapsed = Math.max(0, (now - stopped.time) / 1000);
        lean = spring(elapsed, stopped.speed * 2.1, 13, .47, stopped.speed * .06);
        prop = spring(elapsed, stopped.speed * 3.5, 10, .32);
      }
    }
    draw(mesh(lean, prop, by('prop').checked));
    requestAnimationFrame(tick);
  };
  requestAnimationFrame(tick);
}

if (typeof document !== 'undefined' && document.getElementById('body')) {
  try {
    start();
  } catch (error) {
    document.getElementById('status').value = error.message;
  }
}
