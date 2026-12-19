// 【模块职责】在本地工坊演示原创双骨蒙皮与独立背物局部枢轴的急停余振。
// 【上游入口与下游输出】按钮传入运动状态，解析弹簧更新 WebGL 可见顶点。
// 【线程模型与不变量】只在浏览器本地绘制；不访问或改写任何游戏文件。
// 【安全修改指南】未知骨或挂点必须拒绝，不把原创模型当作原版接线。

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

function renderer(canvas) {
  const gl = canvas.getContext('webgl2', {antialias: false});
  if (!gl) {
    throw new Error('此浏览器未启用 WebGL 2');
  }
  const program = gl.createProgram();
  const attach = (type, source) => {
    const shader = gl.createShader(type);
    gl.shaderSource(shader, source);
    gl.compileShader(shader);
    if (!gl.getShaderParameter(shader, gl.COMPILE_STATUS)) {
      throw new Error(gl.getShaderInfoLog(shader));
    }
    gl.attachShader(program, shader);
  };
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
  attach(gl.VERTEX_SHADER, vertex);
  attach(gl.FRAGMENT_SHADER, fragment);
  gl.linkProgram(program);
  if (!gl.getProgramParameter(program, gl.LINK_STATUS)) {
    throw new Error(gl.getProgramInfoLog(program));
  }
  gl.useProgram(program);
  gl.bindBuffer(gl.ARRAY_BUFFER, gl.createBuffer());
  gl.enableVertexAttribArray(0);
  gl.enableVertexAttribArray(1);
  gl.vertexAttribPointer(0, 2, gl.FLOAT, false, 20, 0);
  gl.vertexAttribPointer(1, 3, gl.FLOAT, false, 20, 8);
  return vertices => {
    gl.clearColor(.03, .06, .086, 1);
    gl.clear(gl.COLOR_BUFFER_BIT);
    gl.bufferData(gl.ARRAY_BUFFER, vertices, gl.DYNAMIC_DRAW);
    gl.drawArrays(gl.TRIANGLES, 0, vertices.length / 5);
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
