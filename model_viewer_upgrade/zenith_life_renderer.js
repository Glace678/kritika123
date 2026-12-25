/* 【模块职责】为自有动作回放的骨架、网格及路径创建当前 WebGL2 上下文的绘制资源。
 * 【上游入口与下游输出】独立骨架和轨迹进入相同着色器；不保存或修改动作记录。
 * 【线程模型与不变量】GPU 资源只属于一次上下文生命期，恢复后重新创建，不沿用失效句柄。
 * 【安全修改指南】修改投影或配色后核对同一合法选帧在上下文恢复前后的画布像素。 */
import {compileProgram} from '/zenith-optics.js';
import {createTrailSurface} from '/zenith-trail-surface.js';
import {pitchRotate, rotated, yawRotate} from '/zenith-life-pose.js';

const BLUE = [.30, .70, .98];
const RED = [.95, .34, .27];
const GOLD = [1., .75, .18];
const GRID = [.27, .38, .50];

function add(a, b) {
  return a.map((n, i) => n + b[i]);
}

function part(lines, a, b, rgb) {
  lines.push([a, rgb], [b, rgb]);
}

function boneRig(lines, actor) {
  const root = actor.position;
  const at = (x, y, z) => add(root, yawRotate(actor.heading, [x, y, z]));
  const aboveChest = (x, y, z) => {
    if (!actor.stopPitch) {
      return at(x, y, z);
    }
    const lean = pitchRotate(actor.stopPitch, [x, y - .56, z]);
    return at(lean[0], lean[1] + .56, lean[2]);
  };
  const chest = aboveChest(0, 1.04 + actor.breath, .02);
  const head = aboveChest(0, 1.42 + actor.breath, .02);
  const gaze = yawRotate(actor.heading, pitchRotate(actor.stopPitch, rotated(actor.q, [0, 0, .48])));
  part(lines, at(0, .56, 0), chest, RED);
  part(lines, chest, head, BLUE);
  part(lines, head, add(head, gaze), GOLD);
  part(lines, aboveChest(-.27, .98 + actor.breath, .02), aboveChest(.27, .98 + actor.breath, .02), BLUE);
  for (const side of [-1, 1]) {
    part(lines, at(side * .14, 0, 0), at(0, .56, 0), BLUE);
    part(lines, aboveChest(side * .27, .98 + actor.breath, .02), aboveChest(side * .36, .62, .02), BLUE);
  }
}

function cameraFrame(actors) {
  const first = actors[0].position;
  const second = actors[1].position;
  const x = (first[0] + second[0]) * .5;
  const z = (first[2] + second[2]) * .5;
  const radius = Math.max(2.6, Math.hypot(first[0] - second[0], first[2] - second[2]) * .8);
  return {x, z, radius, scale: .64 / radius};
}

function geometry(actors, {x, z, radius, scale}) {
  const lines = [];
  for (let i = -4; i <= 4; ++i) {
    const at = i * radius / 4;
    part(lines, [x + at, 0, z - radius], [x + at, 0, z + radius], GRID);
    part(lines, [x - radius, 0, z + at], [x + radius, 0, z + at], GRID);
  }
  for (const actor of actors) {
    boneRig(lines, actor);
  }
  const output = [];
  for (const [[px, y, pz], rgb] of lines) {
    const u = px - x;
    const v = pz - z;
    output.push((.90 * u + .43 * v) * scale, (y - .58 + .42 * (.43 * u - .90 * v)) * scale,
      (.43 * u - .90 * v) * scale * .24, ...rgb);
  }
  return new Float32Array(output);
}

const VS = '#version 300 es\nin vec3 point;in vec3 tint;out vec3 rgb;' +
  'void main(){gl_Position=vec4(point,1.);rgb=tint;}';
const FS = '#version 300 es\nprecision highp float;in vec3 rgb;out vec4 color;' +
  'void main(){color=vec4(rgb,1.);}';

export function painter(canvas) {
  const gl = canvas.getContext('webgl2', {antialias: true, preserveDrawingBuffer: true});
  if (!gl) {
    throw Error('本机回放需要 WebGL2；图形设备目前不可用。');
  }
  const program = compileProgram(gl, VS, FS);
  const vertices = gl.createBuffer();
  const vao = gl.createVertexArray();
  gl.bindVertexArray(vao);
  gl.useProgram(program);
  gl.bindBuffer(gl.ARRAY_BUFFER, vertices);
  ['point', 'tint'].forEach((name, i) => {
    const slot = gl.getAttribLocation(program, name);
    gl.enableVertexAttribArray(slot);
    gl.vertexAttribPointer(slot, 3, gl.FLOAT, false, 24, 12 * i);
  });
  let terrain;
  return (actors, trail, tick, plane) => {
    gl.viewport(0, 0, canvas.width, canvas.height);
    gl.clearColor(.067, .10, .16, 1);
    gl.clear(gl.COLOR_BUFFER_BIT | gl.DEPTH_BUFFER_BIT);
    if (plane) {
      terrain ??= createTrailSurface(gl);
      return terrain(plane, trail, tick);
    }
    if (actors) {
      const camera = cameraFrame(actors);
      let count = 0;
      if (trail) {
        terrain ??= createTrailSurface(gl);
        count = terrain(camera, trail, tick);
      }
      gl.useProgram(program);
      gl.bindVertexArray(vao);
      gl.bindBuffer(gl.ARRAY_BUFFER, vertices);
      const buffer = geometry(actors, camera);
      gl.bufferData(gl.ARRAY_BUFFER, buffer, gl.STREAM_DRAW);
      gl.drawArrays(gl.LINES, 0, buffer.length / 6);
      return count;
    }
    return 0;
  };
}
