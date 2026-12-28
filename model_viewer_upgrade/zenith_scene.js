/* 【模块职责】校验本地场景记录，显示真实碎片多面体及关节四元数方向。
 * 【上游入口与下游输出】仅由文件选择器输入；WebGL2 颜色/深度输出。
 * 【线程模型与不变量】文件长度、网格容量和帧数受限，替换文件清空旧画面。
 * 【安全修改指南】JSON 只作数据；不得把其中字符串作为 HTML、URL 或着色器。 */
import {compileProgram} from '/zenith-optics.js';

const get = key => document.getElementById(key);
const canvas = get('scene-view');
const slider = get('scene-frame');
const report = get('scene-report');
const gl = canvas.getContext('webgl2', {preserveDrawingBuffer: true, antialias: true});
const names = ['无接触', '柱体接触', '关节接触', '未裁决'];
let data;
let fileVersion = 0;

function check(ok) {
  if (!ok) {
    throw Error('记录结构或容量不正确。');
  }
}

function vector(value, count, limit) {
  check(Array.isArray(value) && value.length === count);
  check(value.every(v => Number.isFinite(v) && Math.abs(v) <= limit));
  return value;
}

function rotation(q) {
  vector(q, 4, 1.01);
  check(Math.abs(q.reduce((sum, v) => sum + v * v, 0) - 1) < .001);
}

function shard(piece) {
  vector(piece.position, 3, 32);
  rotation(piece.rotation);
  const {positions, triangles} = piece;
  check(Array.isArray(positions) && positions.length >= 4 && positions.length <= 64);
  check(Array.isArray(triangles) && triangles.length >= 4 && triangles.length <= 128);
  for (const point of positions) {
    vector(point, 3, 8);
  }
  for (const face of triangles) {
    vector(face, 3, positions.length);
    check(new Set(face).size === 3 && face.every(n => Number.isInteger(n) && n >= 0 && n < positions.length));
  }
}

function validate(doc) {
  const paid = doc?.operator === 'paid-practice-scene';
  check((paid || doc?.operator === 'scene-strike') && doc.scope === 'authored local scene');
  if (paid) {
    check(Number.isSafeInteger(doc.castId) && doc.castId > 0);
  }
  check(Array.isArray(doc.frames) && doc.frames.length >= 1 && doc.frames.length <= 240);
  check(Array.isArray(doc.shards) && doc.shards.length <= 20);
  const timed = Object.hasOwn(doc.frames[0], 'shard_poses');
  check(!timed || doc.frames.length <= 120);
  check(!paid || (!timed && doc.frames.length === 4));
  let count = 0;
  for (const [i, frame] of doc.frames.entries()) {
    check(frame.tick === i + 1 && Number.isInteger(frame.kind) && frame.kind >= 0 && frame.kind <= 3);
    check(frame.pieces === count || (frame.pieces === 20 && frame.kind === 1));
    count = frame.pieces;
    check(Object.hasOwn(frame, 'shard_poses') === timed);
    if (timed) {
      poses(frame.shard_poses, count);
    }
    if (frame.kind === 2) {
      check(Number.isInteger(frame.joint) && frame.joint >= 1 && frame.joint <= 11);
      vector(frame.anchor, 3, 32);
      if (paid) {
        vector(frame.angularDelta, 3, 32);
      } else {
        rotation(frame.rotation);
      }
    }
  }
  check(count === doc.shards.length);
  doc.shards.forEach(shard);
  if (timed) {
    const last = doc.frames.at(-1).shard_poses;
    doc.shards.forEach((piece, n) => {
      check([...piece.position, ...piece.rotation].every((value, i) => value === last[n][i]));
    });
  }
  return doc;
}

function poses(rows, count) {
  check(Array.isArray(rows) && rows.length === count);
  for (const pose of rows) {
    vector(pose, 7, 32);
    rotation(pose.slice(3));
  }
}

function sum(a, b) {
  return a.map((v, i) => v + b[i]);
}

function cross(a, b) {
  return [a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0]];
}

function apply(q, v) {
  const axis = q.slice(1);
  const t = cross(axis, v).map(x => x * 2);
  return sum(v, sum(t.map(x => x * q[0]), cross(axis, t)));
}

const vertex = '#version 300 es\nin vec3 point;in vec3 tint;out vec3 rgb;\n' +
  'void main(){rgb=tint;gl_Position=vec4(point,1.); }';
const fragment = '#version 300 es\nprecision highp float;\nin vec3 rgb;out vec4 color;\n' +
  'void main(){color=vec4(rgb,1.); }';
const program = gl && compileProgram(gl, vertex, fragment);
const buffer = gl && gl.createBuffer();
if (gl) {
  gl.bindBuffer(gl.ARRAY_BUFFER, buffer);
  for (const [name, offset] of [['point', 0], ['tint', 12]]) {
    const slot = gl.getAttribLocation(program, name);
    gl.enableVertexAttribArray(slot);
    gl.vertexAttribPointer(slot, 3, gl.FLOAT, false, 24, offset);
  }
}

function draw(vertices, mode, center, zoom) {
  if (!vertices.length) {
    return;
  }
  const packed = [];
  for (const [point, color] of vertices) {
    const [x, y, z] = point.map((n, i) => n - center[i]);
    packed.push((.88 * x + .475 * z) * zoom * .64, (y - .24 * (z - x)) * zoom,
      (.88 * z - .475 * x) * zoom * .14, ...color);
  }
  gl.useProgram(program);
  gl.bindBuffer(gl.ARRAY_BUFFER, buffer);
  gl.bufferData(gl.ARRAY_BUFFER, new Float32Array(packed), gl.STREAM_DRAW);
  gl.drawArrays(mode, 0, vertices.length);
}

function showShards(shards, captured) {
  const points = [];
  const center = [0, 0, 0];
  shards.forEach((piece, n) => {
    const pose = captured?.[n] ?? [...piece.position, ...piece.rotation];
    const world = piece.positions.map(v => sum(pose.slice(0, 3), apply(pose.slice(3), v)));
    piece.position.forEach((v, i) => {
      center[i] += v / shards.length;
    });
    piece.triangles.forEach((face, i) => {
      const light = .45 + .08 * ((i + n) % 6);
      for (const slot of face) {
        points.push([world[slot], [.91 * light, .64 * light, .35 * light]]);
      }
    });
  });
  draw(points, gl.TRIANGLES, center, .94);
}

function showJoint(frame) {
  const lines = [];
  const axes = [[1, 0, 0], [0, 1, 0], [0, 0, 1]];
  const colors = [[1, .28, .28], [.26, .95, .5], [.26, .62, 1]];
  axes.forEach((axis, i) => {
    lines.push([frame.anchor, colors[i]], [sum(frame.anchor, apply(frame.rotation, axis)), colors[i]]);
  });
  draw(lines, gl.LINES, frame.anchor, .85);
}

function update() {
  gl.viewport(0, 0, canvas.width, canvas.height);
  gl.enable(gl.DEPTH_TEST);
  gl.clearColor(.04, .07, .10, 1);
  gl.clear(gl.COLOR_BUFFER_BIT | gl.DEPTH_BUFFER_BIT);
  if (!data) {
    return;
  }
  const frame = data.frames[Number(slider.value) - 1];
  const caption = '第 ' + frame.tick + ' 帧 · ' + names[frame.kind] + ' · 碎片 ' + frame.pieces;
  report.textContent = caption;
  const captured = frame.shard_poses;
  if (frame.pieces && (captured || frame.tick === data.frames.length)) {
    showShards(data.shards, captured);
    if (captured) {
      report.textContent += ' · 实拍碎片位姿';
    }
  }
  if (data.operator === 'paid-practice-scene') {
    report.textContent += ' · 已付费演练 ' + data.castId;
    if (frame.kind === 2) {
      const delta = frame.angularDelta.map(value => value.toFixed(5)).join(', ');
      report.textContent += ' · 关节 ' + frame.joint + ' · 原生角变化 [' + delta + ']';
    }
  } else if (frame.kind === 2) {
    showJoint(frame);
    report.textContent += ' · 关节 ' + frame.joint + ' · 姿态 x ' + frame.rotation[1].toFixed(6);
  }
}

if (gl) {
  slider.addEventListener('input', update);
  get('scene-file').addEventListener('change', async event => {
    const token = ++fileVersion;
    const file = event.target.files[0];
    data = undefined;
    slider.disabled = true;
    report.textContent = '正在本机读取记录…';
    update();
    try {
      check(file && file.size > 0 && file.size <= 1048576);
      const doc = validate(JSON.parse(await file.text()));
      if (token !== fileVersion) {
        return;
      }
      data = doc;
      slider.max = doc.frames.length;
      slider.value = doc.frames.length;
      slider.disabled = false;
      update();
    } catch {
      if (token === fileVersion) {
        report.textContent = '未显示：请选择小于 1 MiB 的有效本地记录。';
      }
    }
  });
  update();
} else {
  report.textContent = '本机 WebGL2 不可用，未显示几何。';
}
