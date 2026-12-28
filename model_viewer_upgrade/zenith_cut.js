/* 【模块职责】验收类型化切面响应并独立绘制两个实际封闭网格。
 * 【上游入口与下游输出】静态本机页面发送选定字节；WebGL2 绘制原生面和封盖。
 * 【线程模型与不变量】版本化请求保证旧或失败结果不滞留；从不执行响应内容。
 * 【安全修改指南】客户端 SHA 仅用于完整性；权限始终来自本机工坊的类型化路由。 */
import {compileProgram} from '/zenith-optics.js';

const byId = id => document.getElementById(id);
const report = byId('cut-report');
const source = byId('cut-file');
const pin = /^[0-9a-f]{64}$/;
let generation = 0;

function requireCut(condition) {
  if (!condition) {
    throw Error('切割结果格式或容量不正确。');
  }
}

function coords(row) {
  return Array.isArray(row) && row.length === 3 &&
    row.every(value => Number.isFinite(value) && Math.abs(value) <= 1001);
}

function faceOK(row, count) {
  return Array.isArray(row) && row.length === 3 && new Set(row).size === 3 &&
    row.every(index => Number.isInteger(index) && index >= 0 && index < count);
}

function surface(shape, label) {
  requireCut(shape?.side === label && Array.isArray(shape.positions) && Array.isArray(shape.triangles));
  requireCut(shape.positions.length >= 4 && shape.positions.length <= 4096 && shape.positions.every(coords));
  requireCut(shape.triangles.length >= 4 && shape.triangles.length <= 8192);
  requireCut(shape.triangles.every(row => faceOK(row, shape.positions.length)));
  requireCut(Number.isInteger(shape.capBegin) && shape.capBegin > 0 && shape.capBegin < shape.triangles.length);
  requireCut(Number.isFinite(shape.volume) && shape.volume > 0 && Number.isInteger(shape.loops) &&
    Number.isInteger(shape.holes) && shape.loops > 0 && shape.holes >= 0 && shape.holes < shape.loops);
}

function typed(doc, plane, selected) {
  requireCut(doc.schema === 'kritika-workshop-sealed-cut-v1' && doc.operator === 'kpu_mesh_slice');
  requireCut(pin.test(doc.sourceSha256) && doc.sourceSha256 === selected && pin.test(doc.nativeSha256));
  requireCut(Array.isArray(doc.plane) && doc.plane.length === 4);
  requireCut(doc.plane.every((value, i) => value === plane[i]));
  requireCut(Number.isSafeInteger(doc.abiWallNs) && doc.abiWallNs >= 0);
  requireCut(Array.isArray(doc.halves) && doc.halves.length === 2);
  surface(doc.halves[0], 'lower');
  surface(doc.halves[1], 'upper');
  return doc;
}

async function digest(bytes) {
  const result = new Uint8Array(await crypto.subtle.digest('SHA-256', bytes));
  return [...result].map(n => n.toString(16).padStart(2, '0')).join('');
}

function cross(a, b) {
  return [a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0]];
}

function dot(a, b) {
  return a.reduce((sum, value, i) => sum + value * b[i], 0);
}

function unit(a) {
  const length = Math.hypot(...a);
  return a.map(value => value / length);
}

function frame(parts) {
  const rows = parts.flatMap(part => part.positions);
  const span = [0, 1, 2].map(i => {
    const axis = rows.map(p => p[i]);
    return [Math.min(...axis), Math.max(...axis)];
  });
  const center = span.map(([a, b]) => (a + b) * .5);
  const size = Math.hypot(...span.map(([a, b]) => b - a));
  requireCut(size > 0 && Number.isFinite(size));
  return {center, scale: 1.8 / size};
}

const VS = '#version 300 es\nin vec3 point;in vec3 tint;out vec3 rgb;' +
  'void main(){rgb=tint;gl_Position=vec4(point,1.);}';
const FS = '#version 300 es\nprecision highp float;in vec3 rgb;out vec4 color;' +
  'void main(){color=vec4(rgb,1.);}';

function renderer(label) {
  const canvas = byId(label);
  const gl = canvas.getContext('webgl2', {antialias: true, preserveDrawingBuffer: true});
  if (!gl) {
    return null;
  }
  const program = compileProgram(gl, VS, FS);
  const vbo = gl.createBuffer();
  const vao = gl.createVertexArray();
  gl.bindVertexArray(vao);
  gl.bindBuffer(gl.ARRAY_BUFFER, vbo);
  for (const [name, offset] of [['point', 0], ['tint', 12]]) {
    const slot = gl.getAttribLocation(program, name);
    gl.enableVertexAttribArray(slot);
    gl.vertexAttribPointer(slot, 3, gl.FLOAT, false, 24, offset);
  }
  return {canvas, gl, program, vbo, vao};
}

const views = [renderer('lower'), renderer('upper')];

function empty(view) {
  if (view) {
    const {gl, canvas} = view;
    gl.viewport(0, 0, canvas.width, canvas.height);
    gl.clearColor(.09, .12, .19, 1);
    gl.clear(gl.COLOR_BUFFER_BIT | gl.DEPTH_BUFFER_BIT);
  }
}

function basis(plane, reverse) {
  const normal = unit(plane.slice(0, 3)).map(x => reverse * x);
  let helper = [0, 1, 0];
  if (Math.abs(normal[1]) > .8) {
    helper = [1, 0, 0];
  }
  const oblique = unit(normal.map((v, i) => v + .76 * helper[i]));
  const right = unit(cross(helper, oblique));
  return [right, cross(oblique, right), oblique.map(x => -x)];
}

function vertexData(shape, transform, axes) {
  const coordinates = shape.positions.map(point => {
    const offset = point.map((v, i) => v - transform.center[i]);
    return axes.map(axis => dot(axis, offset) * transform.scale);
  });
  const flat = [];
  shape.triangles.forEach((tri, index) => {
    const shade = index >= shape.capBegin ? [1., .55, .16] : [.35, .57, .78];
    tri.forEach(i => flat.push(...coordinates[i], ...shade));
  });
  return new Float32Array(flat);
}

function draw(view, shape, transform, axes) {
  empty(view);
  const {gl, program, vbo, vao} = view;
  const vertices = vertexData(shape, transform, axes);
  gl.useProgram(program);
  gl.bindVertexArray(vao);
  gl.bindBuffer(gl.ARRAY_BUFFER, vbo);
  gl.bufferData(gl.ARRAY_BUFFER, vertices, gl.STREAM_DRAW);
  gl.enable(gl.DEPTH_TEST);
  gl.drawArrays(gl.TRIANGLES, 0, vertices.length / 6);
}

async function calculate(file, plane) {
  requireCut(file && file.size > 0 && file.size <= 512 * 1024);
  const payload = await file.arrayBuffer();
  const selected = await digest(payload);
  const response = await fetch('/zenith/cut-result', {
    method: 'POST', credentials: 'same-origin',
    headers: {'Content-Type': 'application/octet-stream', 'X-Zenith-Cut-Plane': plane.join(',')},
    body: payload
  });
  const result = await response.json();
  if (!response.ok) {
    throw Error(result.error ?? '请求已拒绝。');
  }
  requireCut(typeof result.payload === 'string' && result.payload.length <= 2 * 1024 * 1024);
  requireCut(pin.test(result.sha256) && await digest(new TextEncoder().encode(result.payload)) === result.sha256);
  return typed(JSON.parse(result.payload), plane, selected);
}

function render(doc) {
  requireCut(views.every(Boolean));
  const transform = frame(doc.halves);
  draw(views[0], doc.halves[0], transform, basis(doc.plane, 1));
  draw(views[1], doc.halves[1], transform, basis(doc.plane, -1));
  report.textContent = [
    '原生完成：两个独立网格；橙色为封盖。',
    ...doc.halves.map(half => half.side + ': 三角 ' + half.triangles.length + '，孔 ' + half.holes),
    '单次原生调用 ' + (doc.abiWallNs / 1000).toFixed(3) + ' µs（非性能门禁）',
    '输入 SHA-256 ' + doc.sourceSha256
  ].join('\n');
}

byId('cut-form').addEventListener('submit', async event => {
  event.preventDefault();
  const version = ++generation;
  views.forEach(empty);
  report.textContent = '正在切割…';
  try {
    const plane = ['x', 'y', 'z', 'd'].map(key => byId('cut-' + key).valueAsNumber);
    const result = await calculate(source.files[0], plane);
    if (version === generation) {
      render(result);
    }
  } catch (error) {
    if (version === generation) {
      views.forEach(empty);
      report.textContent = error.message;
    }
  }
});

source.addEventListener('change', () => {
  generation++;
  views.forEach(empty);
  report.textContent = '已替换输入，等待切割；原结果已清空。';
});
views.forEach(empty);
