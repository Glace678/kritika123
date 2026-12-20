/* 【模块职责】绘制实际道场身体间距与闪避时钟的三维线框。
 * 【上游入口与下游输出】浏览器只读 DUL1 导出的 XYZ 和 Dash，在独立 WebGL2 画布显示。
 * 【线程模型与不变量】不和现有工坊主渲染或拍照共享 GPU 状态。
 * 【安全修改指南】绿色是实际水平接触阈值轮廓；不得当作未获授权的人体胶囊。 */
import {compileProgram} from '/zenith-optics.js';

const VS = '#version 300 es\nin vec3 point;in vec3 tint;out vec3 color;void main(){' +
  'gl_Position=vec4(point,1.);color=tint;}';
const FS = '#version 300 es\nprecision highp float;in vec3 color;out vec4 pixel;' +
  'void main(){pixel=vec4(color,1.);}';
const GREEN = [.18, .94, .52];
const GOLD = [1., .73, .16];
const POSE = [.52, .68, .83];
const FLOOR = [.25, .37, .52];
const PIECES = 24;

function turn(angle, origin, radius) {
  return [origin[0] + Math.cos(angle) * radius, origin[1], origin[2] + Math.sin(angle) * radius];
}

function line(lines, a, b, color) {
  lines.push([a, color], [b, color]);
}

function rim(lines, position, radius, color) {
  for (let i = 0; i < PIECES; ++i) {
    const first = i * Math.PI * 2 / PIECES;
    const next = (i + 1) * Math.PI * 2 / PIECES;
    line(lines, turn(first, position, radius), turn(next, position, radius), color);
  }
}

function observedSeat(lines, seat, radius) {
  const point = seat.position;
  rim(lines, point, radius, GREEN);
  // Neutral pose stem merely locates the anchor; it has no combat-volume meaning.
  line(lines, point, [point[0], point[1] + .56, point[2]], POSE);
  if (seat.dash > 0) {
    rim(lines, [point[0], point[1] + .13, point[2]], radius * 1.2, GOLD);
  }
}

function castVolume(lines, seat, target, bounds) {
  if (!bounds || !seat.cast) {
    return;
  }
  const [radius, height] = bounds;
  const [x, y, z] = seat.position;
  const low = [x, y - height, z], high = [x, y + height, z];
  let color = [.88, .25, .94];
  if (target.dash || target.guard) {
    color = GOLD;
  }
  if (seat.score) {
    color = [.25, .75, 1.];
  }
  rim(lines, low, radius, color);
  rim(lines, high, radius, color);
  for (let i = 0; i < 8; ++i) {
    const azimuth = i * Math.PI / 4;
    line(lines, turn(azimuth, low, radius), turn(azimuth, high, radius), color);
  }
}

function floor(lines, x, z, size) {
  for (let i = -4; i <= 4; ++i) {
    const offset = i * size * .25;
    line(lines, [x + offset, 0, z - size], [x + offset, 0, z + size], FLOOR);
    line(lines, [x - size, 0, z + offset], [x + size, 0, z + offset], FLOOR);
  }
}

function projected(frame, radius, bounds) {
  const coords = frame.seats.map(seat => seat.position);
  const x = (coords[0][0] + coords[1][0]) * .5;
  const z = (coords[0][2] + coords[1][2]) * .5;
  const range = Math.max(2.8, Math.hypot(coords[0][0] - coords[1][0], coords[0][2] - coords[1][2]) * .86);
  const scale = .62 / range;
  const lines = [];
  floor(lines, x, z, range);
  frame.seats.forEach(seat => observedSeat(lines, seat, radius));
  frame.seats.forEach((seat, i) => castVolume(lines, seat, frame.seats[1 - i], bounds));
  const vertices = [];
  for (const [[px, py, pz], color] of lines) {
    const side = px - x;
    const depth = pz - z;
    vertices.push((.89 * side + .455 * depth) * scale, (py + .39 * (.455 * side - .89 * depth)) * scale,
      (.455 * side - .89 * depth) * scale * .27, ...color);
  }
  return new Float32Array(vertices);
}

export class DojoWire {
  constructor(canvas) {
    this.canvas = canvas;
    this.gl = canvas.getContext('webgl2', {antialias: true, preserveDrawingBuffer: true});
    if (!this.gl) {
      throw Error('本机浏览器没有 WebGL2。');
    }
    const gl = this.gl;
    this.program = compileProgram(gl, VS, FS);
    this.vbo = gl.createBuffer();
    this.vao = gl.createVertexArray();
  }

  draw(frame, radius, bounds) {
    const gl = this.gl;
    gl.viewport(0, 0, this.canvas.width, this.canvas.height);
    gl.clearColor(.058, .091, .145, 1);
    gl.clear(gl.COLOR_BUFFER_BIT | gl.DEPTH_BUFFER_BIT);
    if (!frame) {
      return;
    }
    const raw = projected(frame, radius, bounds);
    gl.useProgram(this.program);
    gl.bindVertexArray(this.vao);
    gl.bindBuffer(gl.ARRAY_BUFFER, this.vbo);
    gl.bufferData(gl.ARRAY_BUFFER, raw, gl.STREAM_DRAW);
    ['point', 'tint'].forEach((kind, index) => {
      const location = gl.getAttribLocation(this.program, kind);
      gl.enableVertexAttribArray(location);
      gl.vertexAttribPointer(location, 3, gl.FLOAT, false, 24, 12 * index);
    });
    gl.enable(gl.DEPTH_TEST);
    gl.drawArrays(gl.LINES, 0, raw.length / 6);
  }
}
