/* 【模块职责】从原创练习回放的有位移贴地位置生成滚动压痕并绘制真正变形的雪面。
 * 【上游入口与下游输出】只读已选 60Hz 记录；生成 R16F 高度图和 WebGL2 网格。
 * 【线程模型与不变量】同一帧重复确定；跳回、换文件或关开关不保留未来压痕。
 * 【安全修改指南】这里只认局部地面平面和位移，不推断脚骨、刀刃碰撞或原版地形。 */
import {compileProgram} from '/zenith-optics.js';

const GRID = 256;
const MESH = 128;
const CONTACT = .04;
const STEP = .135;
const RADIUS = .17;
const MAX_DEPTH = .086;

export function trackStamps(frames) {
  const entries = [];
  const last = [];
  for (const [index, frame] of frames.entries()) {
    for (const [seat, actor] of frame.actors.entries()) {
      const [x, y, z] = actor.position;
      const prior = last[seat];
      last[seat] = contactStamp(entries, index, x, y, z, prior);
    }
  }
  return entries;
}

function contactStamp(entries, index, x, y, z, prior) {
  if (Math.abs(y) > CONTACT) {
    return null;
  }
  if (!prior) {
    return [x, z];
  }
  if (Math.hypot(x - prior[0], z - prior[1]) < STEP) {
    return prior;
  }
  entries.push({index, x, z});
  return [x, z];
}

export function bladeStamps(samples, radius) {
  const entries = [];
  for (let index = 1; index < samples.length; ++index) {
    const [a, b] = [samples[index - 1], samples[index]];
    if (!(a[1] > 0 && b[1] <= 0)) {
      continue;
    }
    const fraction = a[1] / (a[1] - b[1]);
    const dx = b[0] - a[0];
    const dz = b[2] - a[2];
    const x = a[0] + fraction * dx;
    const z = a[2] + fraction * dz;
    const along = Math.hypot(dx, dz);
    if (along > 1.e-6 && Math.abs(x) <= radius - RADIUS && Math.abs(z) <= radius - RADIUS) {
      entries.push({index, x, z, axis: [dx / along, dz / along]});
    }
  }
  return entries;
}

function updateRegion(field, centerX, centerZ, radius, point) {
  const spacing = 2 * radius / (GRID - 1);
  const u = (point.x - centerX + radius) / spacing;
  const v = (point.z - centerZ + radius) / spacing;
  const brush = RADIUS / spacing;
  const iMin = Math.max(0, Math.floor(u - brush));
  const iMax = Math.min(GRID - 1, Math.ceil(u + brush));
  const jMin = Math.max(0, Math.floor(v - brush));
  const jMax = Math.min(GRID - 1, Math.ceil(v + brush));
  for (let j = jMin; j <= jMax; ++j) {
    depositRow(field, j, iMin, iMax, [u, v], brush, point.axis);
  }
}

function distanceSq(x, y, axis) {
  if (!axis) {
    return x ** 2 + y ** 2;
  }
  const along = x * axis[0] + y * axis[1];
  const across = x * axis[1] - y * axis[0];
  return along ** 2 + (across / .26) ** 2;
}

function depositRow(field, j, start, stop, center, brush, axis) {
  for (let i = start; i <= stop; ++i) {
    const distance2 = distanceSq(i - center[0], j - center[1], axis) / (brush * brush);
    if (distance2 < 1) {
      const falloff = (1 - distance2) ** 2;
      const at = j * GRID + i;
      field[at] = Math.max(-MAX_DEPTH, field[at] - .041 * falloff);
    }
  }
}

function indexMesh() {
  const indices = new Uint16Array(6 * (MESH - 1) ** 2);
  let at = 0;
  for (let j = 0; j < MESH - 1; ++j) {
    for (let i = 0; i < MESH - 1; ++i) {
      const a = j * MESH + i;
      indices.set([a, a + 1, a + MESH, a + MESH, a + 1, a + MESH + 1], at);
      at += 6;
    }
  }
  return indices;
}

const VS = `#version 300 es
uniform sampler2D terrain;
uniform float radius;
uniform float scale;
out float compression;
out vec2 slope;
void main() {
  vec2 uv = vec2(gl_VertexID % 128, gl_VertexID / 128) / 127.;
  vec2 world = (uv * 2. - 1.) * radius;
  float y = texture(terrain, uv).r;
  float dx = texture(terrain, uv + vec2(1./256., 0.)).r - y;
  float dz = texture(terrain, uv + vec2(0., 1./256.)).r - y;
  compression = -y;
  slope = vec2(dx, dz) / (2. * radius / 255.);
  float depth = .43 * world.x - .90 * world.y;
  gl_Position = vec4((.90 * world.x + .43 * world.y) * scale,
                     (y - .58 + .42 * depth) * scale, depth * scale * .24, 1.);
}`;
const FS = `#version 300 es
precision highp float;
in float compression;
in vec2 slope;
out vec4 color;
void main() {
  vec3 normal = normalize(vec3(-slope.x, 1., -slope.y));
  float light = max(0., dot(normal, normalize(vec3(.5, .78, .37))));
  vec3 snow = mix(vec3(.49, .61, .72), vec3(.11, .24, .31), clamp(compression / .08, 0., 1.));
  color = vec4(snow * (.56 + .44 * light), 1.);
}`;

export function createTrailSurface(gl) {
  const texture = gl.createTexture();
  gl.bindTexture(gl.TEXTURE_2D, texture);
  gl.texStorage2D(gl.TEXTURE_2D, 1, gl.R16F, GRID, GRID);
  gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MIN_FILTER, gl.LINEAR);
  gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MAG_FILTER, gl.LINEAR);
  gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_S, gl.CLAMP_TO_EDGE);
  gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_T, gl.CLAMP_TO_EDGE);
  const program = compileProgram(gl, VS, FS);
  const radius = gl.getUniformLocation(program, 'radius');
  const scale = gl.getUniformLocation(program, 'scale');
  const heightMap = gl.getUniformLocation(program, 'terrain');
  const mesh = indexMesh();
  const vao = gl.createVertexArray();
  gl.bindVertexArray(vao);
  const index = gl.createBuffer();
  gl.bindBuffer(gl.ELEMENT_ARRAY_BUFFER, index);
  gl.bufferData(gl.ELEMENT_ARRAY_BUFFER, mesh, gl.STATIC_DRAW);
  const field = new Float32Array(GRID * GRID);

  return (camera, stamps, tick) => {
    const count = fill(field, stamps, tick, camera);
    gl.activeTexture(gl.TEXTURE0);
    gl.bindTexture(gl.TEXTURE_2D, texture);
    gl.texSubImage2D(gl.TEXTURE_2D, 0, 0, 0, GRID, GRID, gl.RED, gl.FLOAT, field);
    gl.bindVertexArray(vao);
    gl.useProgram(program);
    gl.uniform1i(heightMap, 0);
    gl.uniform1f(radius, camera.radius);
    gl.uniform1f(scale, camera.scale);
    gl.enable(gl.DEPTH_TEST);
    gl.drawElements(gl.TRIANGLES, mesh.length, gl.UNSIGNED_SHORT, 0);
    gl.disable(gl.DEPTH_TEST);
    return count;
  };
}

function fill(field, stamps, tick, camera) {
  field.fill(0);
  let count = 0;
  for (const stamp of stamps) {
    if (stamp.index > tick) {
      break;
    }
    updateRegion(field, camera.x, camera.z, camera.radius, stamp);
    count += 1;
  }
  return count;
}
