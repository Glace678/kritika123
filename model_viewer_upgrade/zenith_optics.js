/* 【模块职责】为本机模型预览提供三分区 Oklab 色调和以物距计算的薄透镜景深。
 * 【上游入口与下游输出】WebGL2 读取工坊几何颜色、深度及用户调色输入，不触碰原材质。
 * 【线程模型与不变量】分区是显式 UV 预览带；物距及传感器是已声明的预览模型，不冒充游戏镜头。
 * 【安全修改指南（供人类与轻量 AI 阅读）】修改色彩矩阵或相机参数须复测范围、像素变化和关闭时的精确还原。
 */
'use strict';

export const OKLAB_SHADER = `
uniform bool applyDye;
uniform vec3 dyes[3];
vec3 toOklab(vec3 c) {
  vec3 cone = mat3(
    0.4122214708,0.2119034982,0.0883024619,
    0.5363325363,0.6806995451,0.2817188376,
    0.0514459929,0.1073969566,0.6299787005) * c;
  cone = sign(cone) * pow(abs(cone), vec3(1.0/3.0));
  return mat3(
    0.2104542553,1.9779984951,0.0259040371,
    0.7936177850,-2.4285922050,0.7827717662,
   -0.0040720468,0.4505937099,-0.8086757660) * cone;
}
vec3 fromOklab(vec3 v) {
  vec3 cube = mat3(
    1.0,1.0,1.0,
    0.3963377774,-0.1055613458,-0.0894841775,
    0.2158037573,-0.0638541728,-1.2914855480) * v;
  cube *= cube * cube;
  return mat3(
    4.0767416621,-1.2684380046,-0.0041960863,
   -3.3077115913,2.6097574011,-0.7034186147,
    0.2309699292,-0.3413193965,1.7076147010) * cube;
}
vec3 encodeSrgb(vec3 linearColor) {
  vec3 v = clamp(linearColor, 0.0, 1.0);
  return mix(1.055 * pow(v, vec3(1.0/2.4)) - .055, v * 12.92, lessThanEqual(v, vec3(.0031308)));
}
vec3 dyed(float uv, float localLuminance) {
  int zone = min(2, int(floor(clamp(uv, 0.0, 0.999999) * 3.0)));
  vec3 lab = toOklab(dyes[zone]);
  lab.x *= localLuminance;
  return encodeSrgb(fromOklab(lab));
}
`;

const FULLSCREEN_VERTEX = `#version 300 es
out vec2 uv;
void main() {
  const vec2 corners[3] = vec2[3](vec2(-1,-1), vec2(3,-1), vec2(-1,3));
  vec2 p = corners[gl_VertexID];
  uv = .5 * (p + 1.0);
  gl_Position = vec4(p, 0.0, 1.0);
}
`;

const CIRCLE_FRAGMENT = `#version 300 es
precision highp float;
in vec2 uv;
uniform sampler2D colors;
uniform sampler2D depths;
uniform vec2 resolution;
uniform vec2 lens;
uniform float focus;
out vec4 pixel;
float diameter(float distance) {
  return abs(lens.x*lens.x*(distance-focus)/(lens.y*distance*(focus-lens.x)));
}
void main() {
  float center = texture(depths, uv).r;
  vec3 base = texture(colors, uv).rgb;
  float distance = 950.0 + center * 500.0;
  float radius = min(12.0, .5 * diameter(distance) * resolution.x / 36.0);
  const vec2 offsets[8] = vec2[8](
    vec2(.95,0),vec2(0,.95),vec2(-.95,0),vec2(0,-.95),
    vec2(.52,.52),vec2(-.52,.52),vec2(.52,-.52),vec2(-.52,-.52));
  vec3 sum = 3.0 * base;
  float mass = 3.0;
  for (int i=0; i<8; ++i) {
    vec2 nearUV = uv + offsets[i] * radius / resolution;
    float other = texture(depths, nearUV).r;
    float weight = 1.0 - smoothstep(.04, .18, abs(other-center));
    sum += texture(colors, nearUV).rgb * weight;
    mass += weight;
  }
  pixel = vec4(sum / mass, 1.0);
}
`;

export function compileProgram(gl, vertex, fragment) {
  const program = gl.createProgram();
  for (const [kind, input] of [[gl.VERTEX_SHADER, vertex], [gl.FRAGMENT_SHADER, fragment]]) {
    const shader = gl.createShader(kind);
    gl.shaderSource(shader, input);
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
  return program;
}

export function linearColor(hex) {
  const digits = hex.replace('#', '');
  if (!/^[0-9a-f]{6}$/i.test(digits)) {
    throw new RangeError('Color must be a six-digit hex value');
  }
  return [0, 2, 4].map(offset => {
    const value = Number.parseInt(digits.slice(offset, offset + 2), 16) / 255;
    if (value <= .04045) {
      return value / 12.92;
    }
    return ((value + .055) / 1.055) ** 2.4;
  });
}

function makeTexture(gl, dimensions, format, filter) {
  const texture = gl.createTexture();
  gl.bindTexture(gl.TEXTURE_2D, texture);
  gl.texStorage2D(gl.TEXTURE_2D, 1, format, dimensions[0], dimensions[1]);
  gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MIN_FILTER, filter);
  gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MAG_FILTER, filter);
  gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_S, gl.CLAMP_TO_EDGE);
  gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_T, gl.CLAMP_TO_EDGE);
  return texture;
}

export class ThinLens {
  constructor(gl, width, height) {
    this.gl = gl;
    this.dimensions = [width, height];
    this.pass = compileProgram(gl, FULLSCREEN_VERTEX, CIRCLE_FRAGMENT);
    this.buffer = gl.createFramebuffer();
    this.color = makeTexture(gl, this.dimensions, gl.RGBA8, gl.LINEAR);
    this.depth = makeTexture(gl, this.dimensions, gl.DEPTH_COMPONENT24, gl.NEAREST);
    this.use(true);
    gl.framebufferTexture2D(gl.FRAMEBUFFER, gl.COLOR_ATTACHMENT0, gl.TEXTURE_2D, this.color, 0);
    gl.framebufferTexture2D(gl.FRAMEBUFFER, gl.DEPTH_ATTACHMENT, gl.TEXTURE_2D, this.depth, 0);
    if (gl.checkFramebufferStatus(gl.FRAMEBUFFER) !== gl.FRAMEBUFFER_COMPLETE) {
      throw Error('Cannot attach local camera color/depth buffers');
    }
    this.use(false);
    this.uniforms = {};
    for (const name of ['focus', 'lens', 'colors', 'depths', 'resolution']) {
      this.uniforms[name] = gl.getUniformLocation(this.pass, name);
    }
  }

  use(enabled) {
    this.gl.bindFramebuffer(this.gl.FRAMEBUFFER, enabled ? this.buffer : null);
  }

  render(focus) {
    const gl = this.gl;
    this.use(false);
    gl.disable(gl.DEPTH_TEST);
    gl.useProgram(this.pass);
    gl.activeTexture(gl.TEXTURE0);
    gl.bindTexture(gl.TEXTURE_2D, this.color);
    gl.activeTexture(gl.TEXTURE1);
    gl.bindTexture(gl.TEXTURE_2D, this.depth);
    gl.uniform1i(this.uniforms.colors, 0);
    gl.uniform1i(this.uniforms.depths, 1);
    gl.uniform2f(this.uniforms.lens, 50, 2.8);
    gl.uniform2f(this.uniforms.resolution, ...this.dimensions);
    gl.uniform1f(this.uniforms.focus, focus);
    gl.drawArrays(gl.TRIANGLES, 0, 3);
    gl.enable(gl.DEPTH_TEST);
  }
}
