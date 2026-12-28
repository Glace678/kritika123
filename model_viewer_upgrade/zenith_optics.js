/* 【模块职责】为本机模型预览提供三分区 Oklab 色调和以物距计算的薄透镜景深。
 * 【上游入口与下游输出】WebGL2 读取工坊几何颜色、深度及用户调色输入，不触碰原材质。
 * 【线程模型与不变量】分区是显式 UV 预览带；物距及传感器是已声明的预览模型，不冒充游戏镜头。
 * 【安全修改指南（供人类与轻量 AI 阅读）】修改色彩矩阵或相机参数须复测范围、像素变化和关闭时的精确还原。
 */
'use strict';

export const OKLAB_SHADER = `
uniform bool applyDye;
uniform vec3 dyes[3];
uniform bool dyeSlot;
uniform vec3 dyeSlotTarget;
vec3 toOklab(vec3 c) {
  vec3 cone = mat3(
    0.4122214708,0.2119034982,0.0883024619,
    0.5363325363,0.6806995451,0.2817188376,
    0.0514459929,0.1073969566,0.6299787005) * c;
  // One Newton step corrects the driver's approximate cube root without dividing by zero.
  vec3 magnitude = abs(cone);
  vec3 estimate = pow(magnitude, vec3(1.0 / 3.0));
  vec3 nonzero = mix(estimate, vec3(1.0), equal(estimate, vec3(0.0)));
  vec3 correction = (magnitude / (nonzero * nonzero) - estimate) / 3.0;
  cone = sign(cone) * (estimate + correction);
  // Recenter the same Oklab matrix at the middle cone; these are its exact row sums.
  vec2 relative = cone.xz - cone.yy;
  return cone.y * vec3(0.9999999935, 0.0, 0.0000000373)
       + relative.x * vec3(0.2104542553, 1.9779984951, 0.0259040371)
       + relative.y * vec3(-0.0040720468, 0.4505937099, -0.8086757660);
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
vec3 materialDye(vec3 base, bool displayEncoded) {
  vec3 source = clamp(base, 0.0, 1.0);
  if (displayEncoded) {
    source = mix(pow((source + .055) / 1.055, vec3(2.4)), source / 12.92,
                 lessThanEqual(source, vec3(.04045)));
  }
  float lightness = clamp(toOklab(source).x, 0.0, 1.0);
  vec3 target = toOklab(dyeSlotTarget);
  float low = 0.0;
  float high = 1.0;
  for (int step = 0; step < 16; ++step) {
    float scale = (low + high) * .5;
    vec3 rgb = fromOklab(vec3(lightness, target.yz * scale));
    if (all(greaterThanEqual(rgb, vec3(0.0))) && all(lessThanEqual(rgb, vec3(1.0)))) {
      low = scale;
    } else {
      high = scale;
    }
  }
  vec3 inGamut = clamp(fromOklab(vec3(lightness, target.yz * low)), 0.0, 1.0);
  return displayEncoded ? encodeSrgb(inGamut) : inGamut;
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
uniform highp sampler2D depths;
uniform vec2 resolution;
uniform vec2 lens;
uniform float focus;
uniform bool hdr;
uniform float exposure;
out vec4 pixel;
float radiusPixels(float distance) {
  // D24 plus binary32 rounding cannot distinguish smaller focus offsets.
  float offset = abs(distance - focus);
  if (offset <= 0.00025) {
    return 0.0;
  }
  float diameter = lens.x * lens.x * offset / (lens.y * distance * (focus - lens.x));
  return min(12.0, 0.5 * diameter * resolution.x / 36.0);
}
// A depth extremum has no consistent one-sided slope. In particular a thin
// silhouette with background on both sides must not extrapolate either jump.
float limitedSlope(float before, float after) {
  if (sign(before) != sign(after)) {
    return 0.0;
  }
  return sign(before) * min(abs(before), abs(after));
}
float depthAt(ivec2 position, ivec2 limit) {
  return texelFetch(depths, clamp(position, ivec2(0), limit), 0).r;
}
float localSlope(ivec2 origin, ivec2 axis, ivec2 limit, float center) {
  ivec2 lo = origin - axis;
  ivec2 hi = origin + axis;
  float nearDepth = depthAt(lo, limit);
  float farDepth = depthAt(hi, limit);
  float before = center - nearDepth;
  float after = farDepth - center;
  if (any(lessThan(lo, ivec2(0)))) {
    return limitedSlope(after, depthAt(hi + axis, limit) - farDepth);
  }
  if (any(greaterThan(hi, limit))) {
    return limitedSlope(nearDepth - depthAt(lo - axis, limit), before);
  }
  return limitedSlope(before, after);
}
void accumulate(vec2 coord, vec2 slope, float center, inout vec3 sum, inout float mass) {
  vec2 index = coord * resolution - 0.5;
  ivec2 start = ivec2(floor(index));
  vec2 fraction = fract(index);
  ivec2 limit = ivec2(resolution) - 1;
  ivec2 origin = ivec2(gl_FragCoord.xy);
  for (int y = 0; y < 2; ++y) {
    for (int x = 0; x < 2; ++x) {
      ivec2 texel = clamp(start + ivec2(x, y), ivec2(0), limit);
      float depth = depthAt(texel, limit);
      vec2 travel = vec2(texel - origin);
      float predicted = center + dot(slope, travel);
      // Bound D24 sample/subtraction error, including extrapolation over the tap offset.
      float rounding = 0.00000012 * (2.0 + abs(travel.x) + abs(travel.y));
      if (depth > max(center, predicted) + rounding) {
        continue;
      }
      vec2 blend = mix(1.0 - fraction, fraction, vec2(x, y));
      float weight = blend.x * blend.y * (1.0 - smoothstep(.04, .18, abs(depth - center)));
      sum += texelFetch(colors, texel, 0).rgb * weight;
      mass += weight;
    }
  }
}
vec3 displayRadiance(vec3 rgb) {
  vec3 exposed = rgb * exposure;
  return pow(exposed / (vec3(1.0) + exposed), vec3(1.0 / 2.2));
}
vec3 diskGather(ivec2 origin, ivec2 limit, float radius, float center, vec2 slope) {
  vec3 sum = vec3(0.0);
  float mass = 0.0;
  int span = int(ceil(radius));
  for (int y = -span; y <= span; ++y) {
    for (int x = -span; x <= span; ++x) {
      vec2 travel = vec2(x,y);
      float cover = 1.0 - smoothstep(max(0.0, radius - 1.0), radius + 0.5, length(travel));
      if (cover > 0.0) {
        ivec2 at = clamp(origin + ivec2(x,y), ivec2(0), limit);
        float depth = depthAt(at, limit);
        float error = 0.00000012 * (2.0 + abs(travel.x) + abs(travel.y));
        if (depth <= max(center, center + dot(slope, travel)) + error) {
          float weight = cover * (1.0 - smoothstep(.04, .18, abs(depth - center)));
          sum += texelFetch(colors, at, 0).rgb * weight;
          mass += weight;
        }
      }
    }
  }
  return sum / max(mass, 0.000001);
}
void main() {
  ivec2 origin = ivec2(gl_FragCoord.xy);
  float center = texelFetch(depths, origin, 0).r;
  vec3 base = texelFetch(colors, origin, 0).rgb;
  float distance = 950.0 + center * 500.0;
  float radius = radiusPixels(distance);
  if (radius == 0.0) {
    if (hdr) {
      base = displayRadiance(base);
    }
    pixel = vec4(base, 1.0);
    return;
  }
  ivec2 limit = ivec2(resolution) - 1;
  vec2 slope = vec2(localSlope(origin, ivec2(1,0), limit, center),
                    localSlope(origin, ivec2(0,1), limit, center));
  if (hdr) {
    pixel = vec4(displayRadiance(diskGather(origin, limit, radius, center, slope)), 1.0);
    return;
  }
  const vec2 offsets[8] = vec2[8](
    vec2(.95,0),vec2(0,.95),vec2(-.95,0),vec2(0,-.95),
    vec2(.52,.52),vec2(-.52,.52),vec2(.52,-.52),vec2(-.52,-.52));
  vec3 sum = 3.0 * base;
  float mass = 3.0;
  for (int i=0; i<8; ++i) {
    vec2 nearUV = uv + offsets[i] * radius / resolution;
    accumulate(nearUV, slope, center, sum, mass);
  }
  pixel = vec4(sum / mass, 1.0);
}
`;

export function compileProgram(gl, vertex, fragment) {
  const program = gl.createProgram();
  const shaders = [];
  try {
    for (const [kind, input] of [[gl.VERTEX_SHADER, vertex], [gl.FRAGMENT_SHADER, fragment]]) {
      const shader = gl.createShader(kind);
      shaders.push(shader);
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
  } finally {
    for (const shader of shaders) {
      gl.deleteShader(shader);
    }
  }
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
  constructor(gl, width, height, options = {}) {
    this.gl = gl;
    this.hdr = options.hdr === true;
    if (this.hdr && !gl.getExtension('EXT_color_buffer_float')) {
      throw Error('HDR 景深需要 WebGL 浮点色彩缓冲');
    }
    this.dimensions = [width, height];
    this.pass = compileProgram(gl, FULLSCREEN_VERTEX, CIRCLE_FRAGMENT);
    this.buffer = gl.createFramebuffer();
    const format = this.hdr ? gl.RGBA16F : gl.RGBA8;
    this.color = makeTexture(gl, this.dimensions, format, gl.LINEAR);
    this.depth = makeTexture(gl, this.dimensions, gl.DEPTH_COMPONENT24, gl.NEAREST);
    this.use(true);
    gl.framebufferTexture2D(gl.FRAMEBUFFER, gl.COLOR_ATTACHMENT0, gl.TEXTURE_2D, this.color, 0);
    gl.framebufferTexture2D(gl.FRAMEBUFFER, gl.DEPTH_ATTACHMENT, gl.TEXTURE_2D, this.depth, 0);
    if (gl.checkFramebufferStatus(gl.FRAMEBUFFER) !== gl.FRAMEBUFFER_COMPLETE) {
      throw Error('Cannot attach local camera color/depth buffers');
    }
    this.use(false);
    this.uniforms = {};
    for (const name of ['focus', 'lens', 'colors', 'depths', 'resolution', 'hdr', 'exposure']) {
      this.uniforms[name] = gl.getUniformLocation(this.pass, name);
    }
  }

  use(enabled) {
    this.gl.bindFramebuffer(this.gl.FRAMEBUFFER, enabled ? this.buffer : null);
  }

  render(focus, aperture = 2.8, exposure = 1) {
    if (!Number.isFinite(focus) || focus <= 50 || !Number.isFinite(aperture) ||
        aperture < 1.4 || aperture > 16 || !Number.isFinite(exposure) || exposure <= 0) {
      throw new RangeError('Invalid thin lens optics');
    }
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
    gl.uniform2f(this.uniforms.lens, 50, aperture);
    gl.uniform1i(this.uniforms.hdr, Number(this.hdr));
    gl.uniform1f(this.uniforms.exposure, exposure);
    gl.uniform2f(this.uniforms.resolution, ...this.dimensions);
    gl.uniform1f(this.uniforms.focus, focus);
    gl.drawArrays(gl.TRIANGLES, 0, 3);
    gl.enable(gl.DEPTH_TEST);
  }
}

const LMS = [
  [.4122214708, .5363325363, .0514459929],
  [.2119034982, .6806995451, .1073969566],
  [.0883024619, .2817188376, .6299787005],
];
const LAB = [
  [.2104542553, .7936177850, -.0040720468],
  [1.9779984951, -2.4285922050, .4505937099],
  [.0259040371, .7827717662, -.8086757660],
];
const INVERSE_LAB = [
  [1, .3963377774, .2158037573],
  [1, -.1055613458, -.0638541728],
  [1, -.0894841775, -1.2914855480],
];
const RGB = [
  [4.0767416621, -3.3077115913, .2309699292],
  [-1.2684380046, 2.6097574011, -.3413193965],
  [-.0041960863, -.7034186147, 1.7076147010],
];

const FRAMES = [
  [1, 0, 0],
  [0, 1, 0],
  [0, 0, 1],
  [1, 1, 0],
  [1, -1, 0],
  [1, 0, 1],
  [1, 0, -1],
  [0, 1, 1],
  [0, 1, -1],
  [1, 1, 1],
  [1, 1, -1],
  [1, -1, 1],
  [1, -1, -1],
].map(axis => axis.map(value => value / Math.hypot(...axis)));

function dot(a, b) {
  return a[0] * b[0] + a[1] * b[1] + a[2] * b[2];
}

export function linearToLab(rgb) {
  const cones = LMS.map(row => Math.cbrt(dot(row, rgb)));
  return LAB.map(row => dot(row, cones));
}

export function labToLinear(lab) {
  const cones = INVERSE_LAB.map(row => dot(row, lab) ** 3);
  return RGB.map(row => dot(row, cones));
}

function orderedProjection(palette, axis) {
  return palette.map((lab, index) => ({sample: dot(lab, axis), index}))
    .sort((a, b) => (a.sample - b.sample) || (a.index - b.index));
}

export function slicedCouplings(first, second) {
  if (first.length !== second.length || first.length < 1 || first.length > 32) {
    throw new RangeError('Expected equal, bounded palettes');
  }
  for (const color of [...first, ...second]) {
    if (color.length !== 3 || !color.every(Number.isFinite)) {
      throw new RangeError('Expected finite three-channel colors');
    }
  }
  return FRAMES.map(axis => ({
    axis: [...axis], start: orderedProjection(first, axis), end: orderedProjection(second, axis),
  }));
}

export function previewPalette(first, second, amount) {
  if (!Number.isFinite(amount) || amount < 0 || amount > 1) {
    throw new RangeError('Palette transport strength must be between zero and one');
  }
  const left = first.map(linearToLab);
  const right = second.map(linearToLab);
  const slices = slicedCouplings(left, right);
  if (amount === 0) {
    return first.map(color => [...color]);
  }
  const result = left.map(color => [...color]);
  // 13 symmetric projections form a tight frame with Gram matrix (13/3) I.
  for (const {axis, start, end} of slices) {
    for (const [rank, source] of start.entries()) {
      const move = amount * (end[rank].sample - source.sample) * (3 / FRAMES.length);
      for (let k = 0; k < 3; k++) {
        result[source.index][k] += move * axis[k];
      }
    }
  }
  return result.map(color => labToLinear(color).map(value => Math.max(0, Math.min(1, value))));
}
