// 【模块职责】给工坊静止画面保存真实上一帧颜色和深度，并在同投影下沿原 KTSSR 方差盒裁剪。
// 【上游入口与下游输出】OpticsLayer 渲染场景附件后调用，输出当前或带静态历史的纹理。
// 【线程模型与不变量】未知运动明确拒绝，深度不符逐像素拒绝；无附加相机抖动、不替换网页 UI。
// 【安全修改指南（供人类与轻量 AI 阅读）】旧模式不建附件。改历史需要切换、同尺寸、深度对照及真 GL。
import {compileProgram} from '/zenith-optics.js';

const PIXELS = 1920 * 1080;
const DEPTH_LIMIT = (2 / 16777215).toPrecision(16);
function fragment(header, source, math) {
  return header + source + math.math + math.temporal + `
uniform highp sampler2D sourceDepth;
uniform highp sampler2D historyColor;
uniform highp sampler2D historyDepth;
uniform bool dynamicOrbit;
uniform vec3 anglesCurrent;
uniform vec3 anglesPrevious;
uniform float orbitAspect;
uniform vec2 meshShifts;
out vec4 pixel;

vec3 yaw(vec3 p, float a) {
  float c = cos(a), s = sin(a);
  return vec3(c*p.x+s*p.z, p.y, c*p.z-s*p.x);
}
vec3 pitch(vec3 p, float a) {
  float c = cos(a), s = sin(a);
  return vec3(p.x, c*p.y-s*p.z, c*p.z+s*p.y);
}
vec3 roll(vec3 p, float a) {
  float c = cos(a), s = sin(a);
  return vec3(c*p.x-s*p.y, s*p.x+c*p.y, p.z);
}

vec3 earlierProjection(vec2 pixelCenter, float depth) {
  vec2 ndc = 2.0 * pixelCenter / vec2(inputSize) - 1.0;
  vec3 p = vec3(ndc.x * orbitAspect / 2.02, ndc.y / 2.02, 1.0 - 2.0 * depth);
  p.x -= meshShifts.x;
  p = yaw(pitch(roll(p, -anglesCurrent.z), -anglesCurrent.y), -anglesCurrent.x);
  p = roll(pitch(yaw(p, anglesPrevious.x), anglesPrevious.y), anglesPrevious.z);
  p.x += meshShifts.y;
  vec2 earlier = vec2(p.x * 2.02 / orbitAspect, p.y * 2.02);
  return vec3((earlier * .5 + .5) * vec2(inputSize), (1.0 - p.z) * .5);
}

bool continuousPrior(vec3 prior, out vec3 priorColor) {
  vec2 cell = prior.xy - .5;
  ivec2 base = ivec2(floor(cell));
  if (any(lessThan(base, ivec2(0))) || any(greaterThanEqual(base + 1, inputSize))) {
    return false;
  }
  ivec2 right = ivec2(1,0), top = ivec2(0,1);
  vec4 depths = vec4(texelFetch(historyDepth, base, 0).r, texelFetch(historyDepth, base + right, 0).r,
                     texelFetch(historyDepth, base + top, 0).r, texelFetch(historyDepth, base + 1, 0).r);
  float lo = min(min(depths.x, depths.y), min(depths.z, depths.w));
  float hi = max(max(depths.x, depths.y), max(depths.z, depths.w));
  if (hi >= 1.0 || hi - lo > .008) {
    return false;
  }
  vec2 f = fract(cell);
  float interpolated = mix(mix(depths.x, depths.y, f.x), mix(depths.z, depths.w, f.x), f.y);
  if (!historicalAllowed(prior.xy, vec2(inputSize), prior.z, interpolated, .00008, false)) {
    return false;
  }
  vec3 low = mix(texelFetch(historyColor, base, 0).rgb, texelFetch(historyColor, base + right, 0).rgb, f.x);
  vec3 high = mix(texelFetch(historyColor, base + top, 0).rgb, texelFetch(historyColor, base + 1, 0).rgb, f.x);
  priorColor = mix(low, high, f.y);
  return true;
}

void main() {
  ivec2 at = ivec2(gl_FragCoord.xy);
  float depth = texelFetch(sourceDepth, at, 0).x;
  vec3 current = scenePixel(at);
  vec2 deltaPixels = vec2(0);
  vec3 priorColor;
  if (dynamicOrbit) {
    vec3 prior = earlierProjection(gl_FragCoord.xy, depth);
    if (depth >= 1.0 || !continuousPrior(prior, priorColor)) {
      pixel = vec4(current, 0.0);
      return;
    }
    deltaPixels = gl_FragCoord.xy - prior.xy;
  } else {
    float oldDepth = texelFetch(historyDepth, at, 0).x;
    if (!historicalAllowed(gl_FragCoord.xy, vec2(inputSize), depth, oldDepth, ${DEPTH_LIMIT}, false)) {
      pixel = vec4(current, 0.0);
      return;
    }
    priorColor = texelFetch(historyColor, at, 0).rgb;
  }
  vec3 origin = toYCoCg(current);
  vec3 mean = vec3(0);
  vec3 square = vec3(0);
  for (int j = -1; j <= 1; ++j) {
    for (int i = -1; i <= 1; ++i) {
      vec3 delta = toYCoCg(scenePixel(at + ivec2(i, j))) - origin;
      mean += delta;
      square += delta * delta;
    }
  }
  mean /= 9.0;
  vec3 deviation = sqrt(max(vec3(0), square / 9.0 - mean * mean));
  pixel = resolveTemporal(current, priorColor, origin + mean, deviation, deltaPixels, 8.0, .75, true);
}
`;
}

function continuousOrbit(prior, current) {
  if (current.translation && prior && Math.abs(current.shift - prior.shift) > .12) {
    return false;
  }
  return prior && prior.translation === current.translation && prior.signature === current.signature &&
    prior.aspect === current.aspect &&
    current.rotation.every((angle, i) => Math.abs(angle - prior.rotation[i]) <= .18);
}

export class StaticHistory {
  constructor(gl, sources, shaders, alloc) {
    this.gl = gl;
    this.alloc = alloc;
    const [vertex, header, input] = shaders;
    this.program = compileProgram(gl, vertex, fragment(header, input, sources));
    this.fields = Object.fromEntries(['sourceColor', 'sourceDepth', 'historyColor', 'historyDepth', 'inputSize']
      .concat(['dynamicOrbit', 'anglesCurrent', 'anglesPrevious', 'orbitAspect', 'meshShifts'])
      .map(name => [name, gl.getUniformLocation(this.program, name)]));
    this.reset();
  }

  reset() {
    this.signature = null;
    this.orbit = null;
    if (this.size) {
      for (const texture of [this.color, this.depth, this.output]) {
        this.gl.deleteTexture(texture);
      }
      this.gl.deleteFramebuffer(this.prior);
      this.gl.deleteFramebuffer(this.target);
    }
    this.size = null;
  }

  reserve(width, height) {
    if (this.size && this.size[0] === width && this.size[1] === height) {
      return;
    }
    this.reset();
    const gl = this.gl;
    const [texture, framebuffer] = this.alloc;
    gl.activeTexture(gl.TEXTURE0);
    this.color = texture(gl, width, height, gl.RGBA32F);
    this.depth = texture(gl, width, height, gl.DEPTH_COMPONENT24);
    this.output = texture(gl, width, height, gl.RGBA32F);
    this.prior = framebuffer(gl, this.color, this.depth);
    this.target = framebuffer(gl, this.output, null);
    this.size = [width, height];
  }

  resolve(layer, renderKey) {
    const [width, height] = layer.size;
    if (renderKey === null || width * height > PIXELS) {
      this.reset();
      return {color: layer.color, stage: 'off'};
    }
    this.reserve(width, height);
    const gl = this.gl;
    const orbit = typeof renderKey === 'object' ? renderKey : null;
    const ready = orbit ? continuousOrbit(this.orbit, orbit) : this.signature === renderKey;
    if (ready) {
      this.draw(layer, orbit);
    }
    gl.bindFramebuffer(gl.READ_FRAMEBUFFER, layer.scene);
    gl.bindFramebuffer(gl.DRAW_FRAMEBUFFER, this.prior);
    gl.blitFramebuffer(0, 0, width, height, 0, 0, width, height,
      gl.COLOR_BUFFER_BIT | gl.DEPTH_BUFFER_BIT, gl.NEAREST);
    this.signature = orbit ? null : renderKey;
    this.orbit = orbit;
    if (ready) {
      let stage = 'static-depth-check';
      if (orbit) {
        stage = orbit.translation ? 'translation-depth-check' : 'orbit-depth-check';
      }
      return {color: this.output, stage};
    }
    return {color: layer.color, stage: 'first-or-reset'};
  }

  draw(layer, orbit) {
    const gl = this.gl;
    gl.bindFramebuffer(gl.FRAMEBUFFER, this.target);
    gl.viewport(0, 0, ...layer.size);
    gl.useProgram(this.program);
    layer.sampler(this.fields.sourceColor, 0, layer.color);
    layer.sampler(this.fields.sourceDepth, 1, layer.depth);
    layer.sampler(this.fields.historyColor, 2, this.color);
    layer.sampler(this.fields.historyDepth, 3, this.depth);
    gl.uniform2i(this.fields.inputSize, ...layer.size);
    gl.uniform1i(this.fields.dynamicOrbit, Number(Boolean(orbit)));
    if (orbit) {
      gl.uniform3fv(this.fields.anglesCurrent, orbit.rotation);
      gl.uniform3fv(this.fields.anglesPrevious, this.orbit.rotation);
      gl.uniform1f(this.fields.orbitAspect, orbit.aspect);
      gl.uniform2f(this.fields.meshShifts, orbit.shift, this.orbit.shift);
    }
    gl.drawArrays(gl.TRIANGLES, 0, 3);
  }
}
