// 【模块职责】在独立工坊绘制骨骼姿态、三角和程序化涟漪。
// 【上游入口与下游输出】p9.html 通过 /view.js 加载，向现有工坊请求审查或导出；Node 导出供夹具测试。
// 【线程模型与不变量】浏览器渲染循环只用模型坐标、秒和归一化蒙皮；涟漪不接实服状态。
// 【安全修改指南（供人类与轻量 AI 阅读）】更改轨道插值或数值时运行 node --check 并重跑 p9_test_workshop.py。
'use strict';

// Local WebGL inspector. Vectors are in model coordinates, animation time is seconds.
// Keep the original bind-pose conventions and normalized weights. The toy Ripple preview
// is not the server's finite-volume solver; no live data or gameplay state enters this page.
const mix = (left, right, factor) => left.map((x, i) => x * (1 - factor) + right[i] * factor);

function normalize(values) {
  const length = Math.hypot(...values);
  return values.map(value => value / length);
}

function sample(track, time) {
  const index = track.times.findIndex(value => value >= time);
  const values = track.values;
  if (index < 0) {
    return values[values.length - 1];
  }
  if (index === 0) {
    return values[0];
  }

  const start = track.times[index - 1];
  const weight = (time - start) / (track.times[index] - start);
  const left = values[index - 1];
  const right = values[index];
  if (track.path !== 'rotation') {
    return mix(left, right, weight);
  }
  const dot = left.reduce((sum, value, j) => sum + value * right[j], 0);
  const angle = Math.acos(Math.min(1, Math.max(0, dot)));
  if (angle < 1e-5) {
    return normalize(mix(left, right, weight));
  }

  // Sine interpolation takes the short, already sign-corrected rotation arc.
  const first = Math.sin((1 - weight) * angle);
  const second = Math.sin(weight * angle);
  return normalize(left.map((value, j) => value * first + right[j] * second));
}

function point(matrix, position) {
  return [0, 1, 2].map(i =>
    position[0] * matrix[i] + position[1] * matrix[i + 4] +
    position[2] * matrix[i + 8] + matrix[i + 12]);
}

function applyBone(bones, index, position) {
  const bone = bones[index];
  const [x, y, z, w] = bone.rotation;
  const scale = bone.scale || [1, 1, 1];
  const offset = bone.translation || [0, 0, 0];
  const [a, b, c] = position.map((value, axis) => value * scale[axis]);

  // q * p * conjugate(q), using the cross-product form (x,y,z,w quaternion).
  const u = 2 * (y * c - z * b);
  const v = 2 * (z * a - x * c);
  const h = 2 * (x * b - y * a);
  const local = [
    a + w * u + y * h - z * v + offset[0],
    b + w * v + z * u - x * h + offset[1],
    c + w * h + x * v - y * u + offset[2]
  ];
  return bone.parent < 0 ? local : applyBone(bones, bone.parent, local);
}

function skinnedVertex(mesh, index, bones, selected) {
  let coordinates = [0, 0, 0];
  let heat = 0;
  let total = 0;
  mesh.weights[index].forEach((weight, slot) => {
    if (!weight) {
      return;
    }
    const joint = mesh.palette[mesh.joints[index][slot]];
    const source = point(bones[joint].inverseBindMatrix, mesh.positions[index]);
    const end = applyBone(bones, joint, source);
    total += weight;
    if (joint === selected) {
      heat += weight;
    }
    coordinates = coordinates.map((value, axis) => value + weight * end[axis]);
  });
  const color = mix([.18, .77, .91], [1, .37, .16], heat / total);
  return [...coordinates.map(value => value / total), ...color];
}

function pose(doc, seconds, selected) {
  const bones = doc.bones.map(bone => ({...bone}));
  const output = [];
  const clip = doc.animations?.[0];
  if (clip) {
    for (const track of clip.tracks) {
      bones[track.bone][track.path] = sample(track, seconds);
    }
  }
  for (const mesh of doc.primitives) {
    const vertices = mesh.positions.map((_, index) => skinnedVertex(mesh, index, bones, selected));
    for (const index of mesh.indices) {
      output.push(vertices[index]);
    }
  }
  return output;
}

class Ripple {
  constructor(n = 84) {
    this.n = n;
    this.a = new Float32Array(n * n);
    this.b = new Float32Array(n * n);
  }

  impulse(x, y) {
    const n = this.n;
    const i = 1 + Math.round((n - 3) * Math.max(0, Math.min(1, x)));
    const j = 1 + Math.round((n - 3) * Math.max(0, Math.min(1, y)));
    this.a[i + n * j] = .22;
  }

  step() {
    const {a, b, n} = this;
    for (let j = 1; j < n - 1; j++) {
      for (let i = 1; i < n - 1; i++) {
        const k = i + n * j;
        const laplacian = a[k - 1] + a[k + 1] + a[k - n] + a[k + n] - 4 * a[k];
        b[k] = (2 * a[k] - b[k] + .37 * laplacian) * .992;
      }
    }
    this.a = b;
    this.b = a;
  }
}

const $ = selector => document.querySelector(selector);

function setupRendering(gl) {
  const program = gl.createProgram();
  const vertex = 'attribute vec3 p,c;varying vec3 col;void main(){' +
    'gl_Position=vec4(p.x*.536,p.y,p.z*.25,1.);gl_PointSize=5.;col=c;}';
  const fragment = 'precision mediump float;varying vec3 col;void main(){gl_FragColor=vec4(col,1.);}';
  for (const [mode, code] of [[gl.VERTEX_SHADER, vertex], [gl.FRAGMENT_SHADER, fragment]]) {
    const shader = gl.createShader(mode);
    gl.shaderSource(shader, code);
    gl.compileShader(shader);
    if (!gl.getShaderParameter(shader, gl.COMPILE_STATUS)) {
      throw Error(gl.getShaderInfoLog(shader));
    }
    gl.attachShader(program, shader);
  }
  gl.linkProgram(program);
  if (!gl.getProgramParameter(program, gl.LINK_STATUS)) {
    throw Error(gl.getProgramInfoLog(program));
  }
  gl.useProgram(program);
  gl.bindBuffer(gl.ARRAY_BUFFER, gl.createBuffer());
  gl.enable(gl.DEPTH_TEST);
  for (const [name, offset] of [['p', 0], ['c', 12]]) {
    const id = gl.getAttribLocation(program, name);
    gl.enableVertexAttribArray(id);
    gl.vertexAttribPointer(id, 3, gl.FLOAT, false, 24, offset);
  }
}

function loadRig(view, doc) {
  view.doc = doc;
  view.time = 0;
  const low = [Infinity, Infinity, Infinity];
  const high = low.map(value => -value);
  for (const mesh of doc.primitives) {
    for (const position of mesh.positions) {
      position.forEach((value, axis) => {
        low[axis] = Math.min(low[axis], value);
        high[axis] = Math.max(high[axis], value);
      });
    }
  }
  view.focus = mix(low, high, .5);
  view.scale = 1.45 / Math.max(.01, ...high.map((value, axis) => value - low[axis]));
  $('#joint').replaceChildren(...doc.bones.map((bone, i) => new Option(bone.name, String(i))));
  $('#joint').value = String(Math.min(1, doc.bones.length - 1));
  const tracks = doc.animations?.[0]?.tracks || [];
  view.duration = Math.max(.01, ...tracks.map(track => track.times[track.times.length - 1]));
}

async function post(url, doc) {
  const response = await fetch(url, {
    method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify(doc)
  });
  if (!response.ok) {
    throw Error('文件不支持或绑定数据未通过校验');
  }
  return response;
}

function bindFiles(view) {
  fetch('/sample').then(response => response.json()).then(doc => loadRig(view, doc));
  $('#file').onchange = async event => {
    try {
      const file = event.target.files[0];
      if (!file || file.size > 4194304) {
        throw Error('限 4 MiB 以内的 JSON');
      }
      const response = await post('/audit', JSON.parse(await file.text()));
      loadRig(view, (await response.json()).document);
      $('#notice').textContent = '已通过校验。预览第一段动画，导出包含全部片段。';
    } catch (error) {
      $('#notice').textContent = error.message;
    }
  };
  $('#save').onclick = async () => {
    if (!view.doc) {
      return;
    }
    const blob = await (await post('/export', view.doc)).blob();
    const link = document.createElement('a');
    link.href = URL.createObjectURL(blob);
    link.download = 'rig.glb';
    link.click();
    setTimeout(() => URL.revokeObjectURL(link.href), 5000);
  };
}

function period(view) {
  if (view.scene === 'rig') {
    return view.duration;
  }
  return view.scene === 'hit' ? 1.1 : 6;
}

function bindControls(view, canvas) {
  $('#play').onclick = () => {
    view.running = !view.running;
    $('#play').textContent = view.running ? '暂停' : '播放';
  };
  $('#time').oninput = event => {
    view.time = +event.target.value * period(view);
  };
  document.querySelectorAll('[data-scene]').forEach(element => {
    element.onclick = () => {
      document.querySelectorAll('[data-scene]').forEach(button => {
        button.setAttribute('aria-pressed', String(button === element));
      });
      view.scene = element.dataset.scene;
      view.time = 0;
    };
  });
  canvas.onpointerdown = event => {
    const x = event.offsetX / canvas.clientWidth;
    const y = event.offsetY / canvas.clientHeight;
    if (view.scene === 'water') {
      view.wave.impulse((x - .5) * 1.22 + .5, (y - .5) * 1.48 + .5);
    }
    if (view.scene === 'hit') {
      view.hit = [(x - .5) * 3.73, 1 - 2 * y];
      view.time = 0;
    }
  };
}

const EMPTY_VERTICES = new Float32Array(0);

function surfaceBuffers(view, n) {
  if (!view.surfaceCache) {
    view.surfaceCache = new Map();
  }
  let cached = view.surfaceCache.get(n);
  if (!cached) {
    const cells = Math.max(0, n - 1);
    cached = {
      grid: new Float32Array(n * n * 6),
      vertices: new Float32Array(cells * cells * 36)
    };
    view.surfaceCache.set(n, cached);
  }
  return cached;
}

function copyVertex(target, targetOffset, source, sourceOffset) {
  target[targetOffset] = source[sourceOffset];
  target[targetOffset + 1] = source[sourceOffset + 1];
  target[targetOffset + 2] = source[sourceOffset + 2];
  target[targetOffset + 3] = source[sourceOffset + 3];
  target[targetOffset + 4] = source[sourceOffset + 4];
  target[targetOffset + 5] = source[sourceOffset + 5];
}

function copyQuad(vertices, out, grid, index, n) {
  const v00 = (index - n - 1) * 6;
  const v01 = (index - 1) * 6;
  const v10 = (index - n) * 6;
  const v11 = index * 6;
  copyVertex(vertices, out, grid, v00);
  copyVertex(vertices, out + 6, grid, v01);
  copyVertex(vertices, out + 12, grid, v11);
  copyVertex(vertices, out + 18, grid, v00);
  copyVertex(vertices, out + 24, grid, v11);
  copyVertex(vertices, out + 30, grid, v10);
}

function surfaceTriangles(view) {
  const water = view.scene === 'water';
  const n = water ? view.wave.n : 43;
  if (water && view.running) {
    view.wave.step();
  }
  const {grid, vertices} = surfaceBuffers(view, n);
  let out = 0;
  for (let j = 0; j < n; j++) {
    const b = j / (n - 1);
    for (let i = 0; i < n; i++) {
      const a = i / (n - 1);
      const index = i + j * n;
      const base = index * 6;
      if (water) {
        const height = view.wave.a[index];
        const slope = i > 0 ? height - view.wave.a[index - 1] : 0;
        const shine = Math.min(1, Math.abs(15 * slope));
        const inv = 1 - shine;
        grid[base] = (a - .5) * 3.05;
        grid[base + 1] = (.5 - b) * 1.35 + height;
        grid[base + 2] = b;
        grid[base + 3] = .05 * inv + .67 * shine;
        grid[base + 4] = (.32 + .12 * b) * inv + shine;
        grid[base + 5] = .47 * inv + .97 * shine;
      } else {
        const displacement = Math.sin(6 * a - 5 * view.time + 3 * b) * a;
        grid[base] = (a - .5) * 2.7;
        grid[base + 1] = (.5 - b) * 1.3 + .14 * displacement - .1 * a;
        grid[base + 2] = a * displacement;
        grid[base + 3] = .35 + .3 * displacement;
        grid[base + 4] = .53 + .25 * displacement;
        grid[base + 5] = .92 - .18 * b;
      }
      if (i && j) {
        copyQuad(vertices, out, grid, index, n);
        out += 36;
      }
    }
  }
  return {data: vertices, count: out / 6};
}

function impactPoints(view) {
  const output = [];
  for (let i = 0; i < 180; i++) {
    const angle = i * 2.39996;
    const radius = (.22 + 1.3 * ((i * 43) % 101) / 100) * Math.min(1, view.time * 2.7);
    const x = view.hit[0] + Math.cos(angle) * radius;
    const y = view.hit[1] + Math.sin(angle) * radius - .9 * view.time * view.time;
    output.push([x, y, 0, 1 - view.time * .8, .85 * (1 - view.time), .2]);
  }
  return output;
}

function draw(gl, view) {
  let data = EMPTY_VERTICES;
  let count = 0;
  let mode = gl.TRIANGLES;
  const {focus, scale, scene} = view;
  if (scene === 'rig' && view.doc) {
    const output = pose(view.doc, view.time, +$('#joint').value).map(([x, y, z, ...color]) => [
      (x - focus[0] + .25 * (z - focus[2])) * scale,
      (y - focus[1]) * scale,
      (z - focus[2]) * scale,
      ...color
    ]);
    data = new Float32Array(output.flat());
    count = output.length;
  } else if (scene === 'water' || scene === 'cloth') {
    ({data, count} = surfaceTriangles(view));
  } else if (scene === 'hit') {
    mode = gl.POINTS;
    const output = impactPoints(view);
    data = new Float32Array(output.flat());
    count = output.length;
  }
  gl.clearColor(.035, .075, .125, 1);
  gl.clear(gl.COLOR_BUFFER_BIT | gl.DEPTH_BUFFER_BIT);
  gl.bufferData(gl.ARRAY_BUFFER, data, gl.DYNAMIC_DRAW);
  gl.drawArrays(mode, 0, count);
}

function start() {
  const canvas = $('canvas');
  const gl = canvas.getContext('webgl', {antialias: true});
  if (!gl) {
    $('#notice').textContent = '没有 WebGL 上下文，未启动实时预览。';
    return;
  }
  setupRendering(gl);
  const view = {
    running: true, time: 0, scene: 'rig', duration: 2, doc: null,
    focus: [0, 1, 0], scale: .7, hit: [0, 0], wave: new Ripple()
  };
  view.wave.impulse(.45, .55);
  bindFiles(view);
  bindControls(view, canvas);
  let last = 0;
  function update(milliseconds) {
    const delta = Math.max(0, Math.min(.05, (milliseconds - last) * .001));
    last = milliseconds;
    if (view.running) {
      view.time = (view.time + delta * Number($('#rate').value)) % period(view);
    }
    $('#time').value = view.time / period(view);
    $('#clock').textContent = view.time.toFixed(2) + ' s';
    draw(gl, view);
    requestAnimationFrame(update);
  }
  requestAnimationFrame(update);
}

if (typeof module !== 'undefined') {
  module.exports = {sample, pose, Ripple};
} else {
  start();
}
