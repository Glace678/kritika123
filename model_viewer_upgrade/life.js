// 【模块职责】在本地工坊演示原创双骨蒙皮与独立背物局部枢轴的急停余振。
// 【上游入口与下游输出】按钮传入运动状态，解析弹簧更新 WebGL 可见顶点。
// 【线程模型与不变量】只在浏览器本地绘制；不访问或改写任何游戏文件。
// 【安全修改指南】未知骨或挂点必须拒绝，不把原创模型当作原版接线。
import {compileProgram} from '/zenith-optics.js';

export function spring(time, speed, rate, damping, initial = 0) {
  const decay = rate * damping;
  const frequency = rate * Math.sqrt(1 - damping * damping);
  const envelope = Math.exp(-decay * time);
  const sineTerm = (speed + decay * initial) / frequency;
  return envelope * (initial * Math.cos(frequency * time) + sineTerm * Math.sin(frequency * time));
}

function rotated(point, pivot, angle) {
  const dx = point[0] - pivot[0];
  const dy = point[1] - pivot[1];
  return [pivot[0] + dx * Math.cos(angle) - dy * Math.sin(angle),
    pivot[1] + dx * Math.sin(angle) + dy * Math.cos(angle)];
}

const waist = [0, -.12];
const back = [.23, .34];
const lower = [[-.29, -.14], [.20, -.14], [.16, -.73], [-.22, -.73]];
const torso = [[-.36, .44], [.23, .47], [.23, -.20], [-.30, -.20]];
const sword = [[.30, .67], [.38, .61], [.48, -.36], [.40, -.42]];
const quad = [0, 1, 2, 0, 2, 3];

export function skin(point, bones, fraction, angle) {
  if (bones[0] !== 0 || bones[1] !== 1 || fraction < 0 || fraction > 1 ||
      !Number.isFinite(fraction)) {
    throw new Error('未知骨索引或权重');
  }
  const posed = rotated(point, waist, angle);
  return point.map((component, axis) => component * (1 - fraction) + posed[axis] * fraction);
}

export function mesh(angle, offset, hasProp) {
  const output = [];
  const add = (vertices, rgb) => {
    for (const i of quad) {
      output.push(...vertices[i], ...rgb);
    }
  };
  add(lower, [.22, .52, .69]);
  add(torso.map((vertex, i) => skin(vertex, [0, 1], i < 2 ? 1 : .42, angle)), [.43, .78, .91]);
  if (hasProp) {
    const posed = sword.map(point => rotated(rotated(point, back, offset), waist, angle));
    add(posed, [.97, .67, .27]);
  }
  return new Float32Array(output);
}

export const DEFAULT_DRAWCALL_BUDGET = 16;
export const INSTANCE_STRIDE_FLOATS = 16;

export function identityMatrix() {
  return new Float32Array([
    1, 0, 0, 0,
    0, 1, 0, 0,
    0, 0, 1, 0,
    0, 0, 0, 1,
  ]);
}

export function instanceMatrix(tx = 0, ty = 0, scale = 1, angle = 0) {
  const c = Math.cos(angle) * scale;
  const s = Math.sin(angle) * scale;
  return new Float32Array([
    c, s, 0, 0,
    -s, c, 0, 0,
    0, 0, 1, 0,
    tx, ty, 0, 1,
  ]);
}

function resolveMatrix(entry) {
  if (entry && entry.matrix) {
    if (entry.matrix.length !== INSTANCE_STRIDE_FLOATS) {
      throw new RangeError('实例矩阵必须包含 16 个浮点元素');
    }
    return entry.matrix;
  }
  if (entry && (entry.x !== undefined || entry.y !== undefined ||
      entry.scale !== undefined || entry.angle !== undefined)) {
    return instanceMatrix(entry.x || 0, entry.y || 0, entry.scale ?? 1, entry.angle || 0);
  }
  return identityMatrix();
}

function resolveSignature(entry) {
  const material = (entry && entry.material) ? String(entry.material) : 'default';
  let boneSig = 'bones:0,1';
  if (entry && entry.boneSignature) {
    boneSig = String(entry.boneSignature);
  } else if (entry && Array.isArray(entry.bones)) {
    boneSig = 'bones:' + entry.bones.join(',');
  }
  return {material, boneSignature: boneSig, key: `${material}|${boneSig}`};
}

export function groupInstances(instances, defaultVertices = null) {
  if (!Array.isArray(instances)) {
    throw new TypeError('instances 必须为数组');
  }
  const buckets = new Map();
  for (const entry of instances) {
    const {material, boneSignature, key} = resolveSignature(entry);
    const vertices = (entry && entry.vertices) || defaultVertices;
    if (!vertices || vertices.length === 0 || vertices.length % 5 !== 0) {
      throw new RangeError('实例批次缺少有效顶点缓冲');
    }
    let group = buckets.get(key);
    if (!group) {
      group = {key, material, boneSignature, vertices, entries: []};
      buckets.set(key, group);
    }
    group.entries.push(resolveMatrix(entry));
  }
  const batches = [];
  for (const group of buckets.values()) {
    const count = group.entries.length;
    const matrices = new Float32Array(count * INSTANCE_STRIDE_FLOATS);
    for (let i = 0; i < count; i++) {
      matrices.set(group.entries[i], i * INSTANCE_STRIDE_FLOATS);
    }
    batches.push({
      key: group.key,
      material: group.material,
      boneSignature: group.boneSignature,
      vertices: group.vertices,
      count,
      matrices,
    });
  }
  return batches;
}

export function enforceDrawCallBudget(batches, maxDrawCalls = DEFAULT_DRAWCALL_BUDGET) {
  if (!Number.isInteger(maxDrawCalls) || maxDrawCalls < 0) {
    throw new RangeError('maxDrawCalls 必须为非负整数');
  }
  const submitted = batches.slice(0, maxDrawCalls);
  const dropped = batches.slice(maxDrawCalls);
  const totalInstances = batches.reduce((sum, b) => sum + b.count, 0);
  const renderedInstances = submitted.reduce((sum, b) => sum + b.count, 0);
  const warnings = dropped.length > 0
    ? [`DrawCall budget exceeded: ${batches.length} > ${maxDrawCalls}, truncated ${dropped.length} batch(es)`]
    : [];
  return {
    submitted,
    drawCalls: submitted.length,
    totalBatches: batches.length,
    truncatedBatches: dropped.length,
    truncatedKeys: dropped.map(b => b.key),
    totalInstances,
    renderedInstances,
    droppedInstances: totalInstances - renderedInstances,
    budget: maxDrawCalls,
    budgetExceeded: dropped.length > 0,
    warnings,
  };
}

function setupInstancedAttributes(gl, meshBuffer, instanceBuffer) {
  gl.bindBuffer(gl.ARRAY_BUFFER, meshBuffer);
  gl.enableVertexAttribArray(0);
  gl.enableVertexAttribArray(1);
  gl.vertexAttribPointer(0, 2, gl.FLOAT, false, 20, 0);
  gl.vertexAttribPointer(1, 3, gl.FLOAT, false, 20, 8);
  gl.bindBuffer(gl.ARRAY_BUFFER, instanceBuffer);
  for (let col = 0; col < 4; col++) {
    const loc = 2 + col;
    gl.enableVertexAttribArray(loc);
    gl.vertexAttribPointer(loc, 4, gl.FLOAT, false, 64, col * 16);
    gl.vertexAttribDivisor(loc, 1);
  }
}

const INSTANCED_VERTEX = `#version 300 es
layout(location = 0) in vec2 point;
layout(location = 1) in vec3 color;
layout(location = 2) in vec4 instCol0;
layout(location = 3) in vec4 instCol1;
layout(location = 4) in vec4 instCol2;
layout(location = 5) in vec4 instCol3;
out vec3 shaded;
void main() {
  mat4 model = mat4(instCol0, instCol1, instCol2, instCol3);
  gl_Position = model * vec4(point, 0.0, 1.0);
  shaded = color;
}`;

const INSTANCED_FRAGMENT = `#version 300 es
precision mediump float;
in vec3 shaded;
out vec4 color;
void main() {
  color = vec4(shaded, 1.0);
}`;

function submitBatches(gl, meshBuffer, instanceBuffer, plan) {
  for (const batch of plan.submitted) {
    gl.bindBuffer(gl.ARRAY_BUFFER, meshBuffer);
    gl.bufferData(gl.ARRAY_BUFFER, batch.vertices, gl.DYNAMIC_DRAW);
    gl.bindBuffer(gl.ARRAY_BUFFER, instanceBuffer);
    gl.bufferData(gl.ARRAY_BUFFER, batch.matrices, gl.DYNAMIC_DRAW);
    gl.drawArraysInstanced(gl.TRIANGLES, 0, batch.vertices.length / 5, batch.count);
  }
}

export function renderer(canvas, options = {}) {
  const gl = canvas.getContext('webgl2', {antialias: false});
  if (!gl) {
    throw new Error('此浏览器未启用 WebGL 2');
  }
  const defaultBudget = options.maxDrawCalls ?? DEFAULT_DRAWCALL_BUDGET;
  const program = compileProgram(gl, INSTANCED_VERTEX, INSTANCED_FRAGMENT);
  gl.useProgram(program);
  if (gl.createVertexArray) {
    gl.bindVertexArray(gl.createVertexArray());
  }
  const meshBuffer = gl.createBuffer();
  const instanceBuffer = gl.createBuffer();
  setupInstancedAttributes(gl, meshBuffer, instanceBuffer);
  const singleMatrix = identityMatrix();
  const draw = (input, sharedVertices = null, frameOptions = {}) => {
    const budget = frameOptions.maxDrawCalls ?? defaultBudget;
    gl.clearColor(.03, .06, .086, 1);
    gl.clear(gl.COLOR_BUFFER_BIT);
    const batches = Array.isArray(input)
      ? groupInstances(input, sharedVertices)
      : [{
          key: 'default|bones:0,1',
          material: 'default',
          boneSignature: 'bones:0,1',
          vertices: input,
          count: 1,
          matrices: singleMatrix,
        }];
    const plan = enforceDrawCallBudget(batches, budget);
    submitBatches(gl, meshBuffer, instanceBuffer, plan);
    draw.lastStats = plan;
    return plan;
  };
  draw.lastStats = null;
  return draw;
}

export function buildCrowdGrid(count, material = 'default', boneSignature = 'bones:0,1') {
  const cols = Math.max(1, Math.ceil(Math.sqrt(count)));
  const rows = Math.max(1, Math.ceil(count / cols));
  const scale = Math.min(1, 1.7 / Math.max(cols, rows));
  const items = new Array(count);
  for (let i = 0; i < count; i++) {
    const c = i % cols;
    const r = Math.floor(i / cols);
    const tx = cols === 1 ? 0 : -0.88 + (1.76 * c) / (cols - 1);
    const ty = rows === 1 ? 0 : 0.88 - (1.76 * r) / (rows - 1);
    items[i] = {material, boneSignature, matrix: instanceMatrix(tx, ty, scale, 0)};
  }
  return items;
}

function readIntInput(element, fallback, minimum) {
  if (!element) {
    return fallback;
  }
  const parsed = Number.parseInt(element.value, 10);
  return Number.isFinite(parsed) ? Math.max(minimum, parsed) : fallback;
}

function start() {
  const by = id => document.getElementById(id);
  const status = by('status');
  const draw = renderer(by('body'));
  let moving = 0;
  let stopped = null;
  let cached = {count: 1, items: null};
  const labels = ['静止', '走动', '跑动'];
  const mode = () => {
    const s = draw.lastStats;
    const suffix = s && (s.totalInstances > 1 || s.budgetExceeded)
      ? ` · 实例 ${s.renderedInstances}/${s.totalInstances} · DrawCall ${s.drawCalls}/${s.budget}`
      : '';
    status.value = labels[moving] + suffix;
  };
  const resume = next => {
    moving = next;
    stopped = null;
    mode();
  };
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
    const verts = mesh(lean, prop, by('prop').checked);
    const count = readIntInput(by('crowd'), 1, 1);
    const maxDrawCalls = readIntInput(by('budget'), DEFAULT_DRAWCALL_BUDGET, 0);
    if (count > 1) {
      if (!cached.items || cached.count !== count) {
        cached = {count, items: buildCrowdGrid(count)};
      }
      draw(cached.items, verts, {maxDrawCalls});
      mode();
    } else {
      draw(verts, null, {maxDrawCalls});
    }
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
