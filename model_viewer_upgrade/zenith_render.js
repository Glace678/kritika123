/* 【模块职责】把已打开的真实网格送入全精度场景、结构张量和12 tap空间重建预览。
 * 【上游入口与下游输出】只使用工坊回环源；实际写入 WebGL2 深度及颜色，不读原作材质。
 * 【线程模型与不变量】纯光学分支显式开启，全部查询和生成在页内，关闭恢复旧绘制路径。
 * 【安全修改指南（供人类与轻量 AI 阅读）】不降低缓冲精度，不把代理光照、浏览器或 CPU 当实机。
 */
'use strict';

import {compileProgram, OKLAB_SHADER} from '/zenith-optics.js';
import {DAYLIGHT_SHADER} from '/zenith-daylight.js';

import {StaticHistory} from '/zenith-temporal-live.js';

const FULLSCREEN = `#version 300 es
void main() {
  vec2 corners[3] = vec2[3](vec2(-1,-1), vec2(3,-1), vec2(-1,3));
  gl_Position = vec4(corners[gl_VertexID], 0.0, 1.0);
}
`;

const HEADER = `#version 300 es
precision highp float;
precision highp int;
#define float2 vec2
#define float3 vec3
#define float4 vec4
#define int2 ivec2
`;

const SOURCE = `
uniform highp sampler2D sourceColor;
uniform ivec2 inputSize;
vec3 scenePixel(ivec2 location) {
  return texelFetch(sourceColor, clamp(location, ivec2(0), inputSize-1), 0).xyz;
}
`;

export async function readOpticsSources() {
  const response = await fetch('/zenith/lighting-source', {cache: 'no-store'});
  if (!response.ok) {
    throw Error('本机光学源码不可用。');
  }
  return response.json();
}

function tensorFragment(sources) {
  return HEADER + SOURCE + sources.math + sources.spatial + `
out vec4 pixel;
void main() {
  pixel = vec4(gatherTensor(ivec2(gl_FragCoord.xy)), 1.0);
}
`;
}

function displayFragment(sources) {
  return HEADER + SOURCE + sources.math + sources.spatial + `
uniform highp sampler2D sourceDepth;
uniform highp sampler2D tensors;
uniform vec2 outputSize;
uniform bool useRim;
uniform bool useSpatial;
uniform bool horizonAO;
out vec4 pixel;
float sampleDepth(vec2 coord) {
  ivec2 at = clamp(ivec2(floor(coord)), ivec2(0), inputSize-1);
  return texelFetch(sourceDepth, at, 0).x;
}
float rim(vec2 target, vec2 inputPixel) {
  vec2 light = normalize(vec2(.44, .69));
  float center = sampleDepth(inputPixel);
  vec2 scaledOffset = 2.0 * light * vec2(inputSize) / target;
  float beyond = sampleDepth(inputPixel + scaledOffset);
  return center < .99999 ? smoothstep(.012, .025, beyond - center) : 0.0;
}
bool depthPoint(ivec2 at, out vec3 point) {
  point = vec3(0.);
  if (any(lessThan(at, ivec2(0))) || any(greaterThanEqual(at, inputSize))) return false;
  float depth = texelFetch(sourceDepth,at,0).x;
  if (depth >= 1.0) return false;
  vec2 ndc = 2.0 * (vec2(at) + .5) / vec2(inputSize) - 1.0;
  float aspect = outputSize.x / outputSize.y;
  point = vec3(ndc.x * aspect / 2.02, ndc.y / 2.02, 1.0 - 2.0 * depth);
  return true;
}

bool tangent(ivec2 at, ivec2 axis, vec3 center, out vec3 edge) {
  vec3 minusPoint, plusPoint;
  bool left = depthPoint(at-axis, minusPoint);
  bool right = depthPoint(at+axis, plusPoint);
  if (!left && !right) return false;
  vec3 a = center - minusPoint;
  vec3 b = plusPoint - center;
  edge = a;
  if (!left || (right && abs(b.z) < abs(a.z))) edge = b;
  // 几何断边不能恢复出可靠的同一表面法线。
  return abs(edge.z) <= .045;
}

float directionalHorizon(ivec2 at, ivec2 axis, vec3 center, vec3 normal) {
  float best = 0.0;
  for (int step = 1; step <= 4; ++step) {
    vec3 hit;
    if (!depthPoint(at+axis*(3*step), hit)) continue;
    vec3 ray = hit-center;
    float reach = length(ray);
    if (reach > .18) continue;
    float above = max(dot(normal,ray) - .007, 0.);
    best = max(best, above / max(reach,.001) * (1.0 - reach/.18));
  }
  return best;
}

float horizonVisibility(ivec2 at) {
  vec3 center, horizontal, vertical;
  if (!depthPoint(at,center) || !tangent(at,ivec2(1,0),center,horizontal) ||
      !tangent(at,ivec2(0,1),center,vertical)) return 1.0;
  vec3 normal = normalize(cross(horizontal,vertical));
  ivec2 axes[8] = ivec2[8](ivec2(1,0),ivec2(1,1),ivec2(0,1),ivec2(-1,1),
                           ivec2(-1,0),ivec2(-1,-1),ivec2(0,-1),ivec2(1,-1));
  float total = 0.0;
  for (int i = 0; i < 8; ++i) total += directionalHorizon(at, axes[i], center, normal);
  return 1.0 - .62 * total / 8.0;
}

void main() {
  vec2 inputPixel = gl_FragCoord.xy * vec2(inputSize) / outputSize;
  ivec2 nearest = clamp(ivec2(floor(inputPixel)), ivec2(0), inputSize-1);
  vec3 color = scenePixel(nearest);
  if (useSpatial) {
    vec4 frame = tangentFrame(texelFetch(tensors, nearest, 0).xyz);
    color = spatialResolve(inputPixel - 0.5, frame);
  }
  if (useRim) {
    color = hueShoulder(color * 1.8 + rim(outputSize, inputPixel) * vec3(.23,.16,.07), .65);
  }
  if (horizonAO) color *= horizonVisibility(nearest);
  pixel = vec4(color, 1.0);
}
`;
}

export function geometryLighting(sources) {
  return HEADER + `
in vec3 normalView;
in vec2 uvPreview;
uniform float shell;
out vec4 color;
` + OKLAB_SHADER + DAYLIGHT_SHADER + sources.cel + `
void main() {
  if (shell > 0.0) {
    color = vec4(.024,.042,.065,1.0);
    return;
  }
  vec3 n = normalize(normalView);
  if (!gl_FrontFacing) {
    n = -n;
  }
  vec3 light = daylightLight(normalize(vec3(.44,.69,.6)));
  vec3 halfway;
  float valid = safeShading(light, vec3(0.0,0.0,1.0), halfway);
  float angle = dot(n, light);
  float halfLambert = .5 + .5 * angle;
  vec3 lit = celRamp(halfLambert, vec3(.13,.17,.29), vec3(.82,.29,.28),
    vec3(.83,.73,.63), vec2(.46,.67), .06);
  vec3 upright = abs(n.y) > .98 ? vec3(1,0,0) : vec3(0,1,0);
  vec3 tangent = normalize(cross(n, upright));
  float hairFirst = hairLobe(tangent, n, halfway, .12, 30.0);
  float hairSecond = hairLobe(tangent, n, halfway, -.35, 10.0);
  float spec = gGXNormal(max(0.0, dot(n, halfway)), .35);
  vec3 fresnel = schlick(clamp(halfway.z, 0.0, 1.0), vec3(.055,.048,.042));
  vec3 highlight = valid * max(0.0, angle) * (min(.35, spec) * fresnel +
    .07 * hairFirst * vec3(.85,.65,.38) + .03 * hairSecond * vec3(.38,.49,.74));
  if (applyDye) {
    lit = dyed(uvPreview.x, .54 + .44 * halfLambert);
  }
  vec3 surface = daylightSurface(lit + highlight, n);
  if (dyeSlot) {
    surface = materialDye(surface, false);
  }
  color = vec4(surface, 1.0);
}
`;
}

function texture(gl, width, height, format) {
  const value = gl.createTexture();
  gl.bindTexture(gl.TEXTURE_2D, value);
  gl.texStorage2D(gl.TEXTURE_2D, 1, format, width, height);
  for (const name of [gl.TEXTURE_MIN_FILTER, gl.TEXTURE_MAG_FILTER]) {
    gl.texParameteri(gl.TEXTURE_2D, name, gl.NEAREST);
  }
  for (const name of [gl.TEXTURE_WRAP_S, gl.TEXTURE_WRAP_T]) {
    gl.texParameteri(gl.TEXTURE_2D, name, gl.CLAMP_TO_EDGE);
  }
  return value;
}

function framebuffer(gl, value, depth) {
  const buffer = gl.createFramebuffer();
  gl.bindFramebuffer(gl.FRAMEBUFFER, buffer);
  gl.framebufferTexture2D(gl.FRAMEBUFFER, gl.COLOR_ATTACHMENT0, gl.TEXTURE_2D, value, 0);
  if (depth) {
    gl.framebufferTexture2D(gl.FRAMEBUFFER, gl.DEPTH_ATTACHMENT, gl.TEXTURE_2D, depth, 0);
  }
  if (gl.checkFramebufferStatus(gl.FRAMEBUFFER) !== gl.FRAMEBUFFER_COMPLETE) {
    throw Error('本机不能建立全精度渲染附件。');
  }
  return buffer;
}

function locs(gl, program, names) {
  return Object.fromEntries(names.map(name => [name, gl.getUniformLocation(program, name)]));
}

// 名义附件字节：RGBA32F 16，DEPTH_COMPONENT24 按 4 对齐；不计驱动开销或画布。
const SCENE_BPP = 16 + 4 + 16;
const HISTORY_BPP = 16 + 4 + 16;

function dimensionsFor(width, height, ratio, cap) {
  const dims = [Math.max(4, Math.round(width * ratio)), Math.max(4, Math.round(height * ratio))];
  if (!cap || dims[0] * dims[1] * SCENE_BPP <= cap) {
    return dims;
  }
  if (cap < 16 * SCENE_BPP) {
    throw Error('光学附件预算低于最小场景。');
  }
  let low = 0;
  let high = ratio;
  let feasible = [4, 4];
  for (let step = 0; step < 32; step++) {
    const scale = (low + high) / 2;
    const candidate = [Math.max(4, Math.floor(width * scale)), Math.max(4, Math.floor(height * scale))];
    if (candidate[0] * candidate[1] * SCENE_BPP <= cap) {
      feasible = candidate;
      low = scale;
    } else {
      high = scale;
    }
  }
  return feasible;
}

export class OpticsLayer {
  constructor(gl, sources) {
    this.gl = gl;
    if (!gl.getExtension('EXT_color_buffer_float')) {
      throw Error('本机缺少全32位浮点颜色附件，未启动光学预览。');
    }
    this.tensorPass = compileProgram(gl, FULLSCREEN, tensorFragment(sources));
    this.displayPass = compileProgram(gl, FULLSCREEN, displayFragment(sources));
    this.tensorLocations = locs(gl, this.tensorPass, ['sourceColor', 'inputSize']);
    const names = ['sourceColor', 'inputSize', 'sourceDepth', 'tensors',
      'outputSize', 'useRim', 'useSpatial', 'horizonAO'];
    this.displayLocations = locs(gl, this.displayPass, names);
    this.size = null;
    this.sceneFormat = null;
    this.sources = sources;
  }

  releaseScene() {
    const gl = this.gl;
    for (const value of [this.color, this.depth, this.moments]) {
      if (value) {
        gl.deleteTexture(value);
      }
    }
    if (this.scene) {
      gl.deleteFramebuffer(this.scene);
    }
    if (this.tensor) {
      gl.deleteFramebuffer(this.tensor);
    }
    this.color = this.depth = this.moments = this.scene = this.tensor = null;
    this.size = null;
  }

  replace(width, height) {
    const gl = this.gl;
    this.releaseScene();
    gl.activeTexture(gl.TEXTURE0);
    this.color = texture(gl, width, height, gl.RGBA32F);
    this.depth = texture(gl, width, height, gl.DEPTH_COMPONENT24);
    this.moments = texture(gl, width, height, gl.RGBA32F);
    this.scene = framebuffer(gl, this.color, this.depth);
    this.tensor = framebuffer(gl, this.moments, null);
    this.size = [width, height];
    this.sceneFormat = 'RGBA32F';
  }

  begin(outWidth, outHeight, ratio, cap = 0) {
    const [width, height] = dimensionsFor(outWidth, outHeight, ratio, cap);
    const resized = !this.size || width !== this.size[0] || height !== this.size[1];
    const pixels = width * height;
    this.cap = cap;
    this.historyLimited = cap > 0 && pixels * (SCENE_BPP + HISTORY_BPP) > cap;
    if (cap && (resized || this.historyLimited)) {
      this.resetHistory();
    }
    if (resized) {
      this.replace(width, height);
    }
    const gl = this.gl;
    gl.bindFramebuffer(gl.FRAMEBUFFER, this.scene);
    gl.viewport(0, 0, width, height);
    return this.size;
  }

  sampler(location, code, value) {
    const gl = this.gl;
    gl.activeTexture(gl.TEXTURE0 + code);
    gl.bindTexture(gl.TEXTURE_2D, value);
    gl.uniform1i(location, code);
  }

  resetHistory() {
    this.history?.reset();
  }

  nominalBytes() {
    const bytes = size => size ? size[0] * size[1] : 0;
    return SCENE_BPP * bytes(this.size) + HISTORY_BPP * bytes(this.history?.size);
  }

  resolvedFrame(renderKey) {
    if (renderKey !== null && this.historyLimited) {
      return {color: this.color, stage: 'budget-off'};
    }
    if (renderKey === null) {
      this.resetHistory();
      return {color: this.color, stage: 'off'};
    }
    if (!this.history) {
      this.history = new StaticHistory(this.gl, this.sources,
        [FULLSCREEN, HEADER, SOURCE], [texture, framebuffer]);
    }
    return this.history.resolve(this, renderKey);
  }

  display(outWidth, outHeight, reconstruct, rim, renderKey = null, horizonAO = false) {
    const gl = this.gl;
    gl.disable(gl.DEPTH_TEST);
    const frame = this.resolvedFrame(renderKey);
    if (reconstruct) {
      gl.bindFramebuffer(gl.FRAMEBUFFER, this.tensor);
      gl.viewport(0, 0, ...this.size);
      gl.useProgram(this.tensorPass);
      this.sampler(this.tensorLocations.sourceColor, 0, frame.color);
      gl.uniform2i(this.tensorLocations.inputSize, ...this.size);
      gl.drawArrays(gl.TRIANGLES, 0, 3);
    }
    gl.bindFramebuffer(gl.FRAMEBUFFER, null);
    gl.viewport(0, 0, outWidth, outHeight);
    gl.useProgram(this.displayPass);
    const value = this.displayLocations;
    this.sampler(value.sourceColor, 0, frame.color);
    this.sampler(value.sourceDepth, 1, this.depth);
    this.sampler(value.tensors, 2, this.moments);
    gl.uniform2i(value.inputSize, ...this.size);
    gl.uniform2f(value.outputSize, outWidth, outHeight);
    gl.uniform1i(value.useRim, rim ? 1 : 0);
    gl.uniform1i(value.useSpatial, reconstruct ? 1 : 0);
    gl.uniform1i(value.horizonAO, Number(horizonAO));
    gl.drawArrays(gl.TRIANGLES, 0, 3);
    gl.enable(gl.DEPTH_TEST);
    return frame.stage;
  }
}
