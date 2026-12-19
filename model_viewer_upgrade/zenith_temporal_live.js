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
out vec4 pixel;
void main() {
  ivec2 at = ivec2(gl_FragCoord.xy);
  float depth = texelFetch(sourceDepth, at, 0).x;
  float oldDepth = texelFetch(historyDepth, at, 0).x;
  vec3 current = scenePixel(at);
  if (!historicalAllowed(gl_FragCoord.xy, vec2(inputSize), depth, oldDepth, ${DEPTH_LIMIT}, false)) {
    pixel = vec4(current, 0.0);
    return;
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
  pixel = resolveTemporal(current, texelFetch(historyColor, at, 0).rgb,
     origin + mean, deviation, vec2(0), 1.0, .75, true);
}
`;
}

export class StaticHistory {
  constructor(gl, sources, shaders, alloc) {
    this.gl = gl;
    this.alloc = alloc;
    const [vertex, header, input] = shaders;
    this.program = compileProgram(gl, vertex, fragment(header, input, sources));
    this.fields = Object.fromEntries(['sourceColor', 'sourceDepth', 'historyColor', 'historyDepth', 'inputSize']
      .map(name => [name, gl.getUniformLocation(this.program, name)]));
    this.reset();
  }

  reset() {
    this.signature = null;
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
    const ready = this.signature === renderKey;
    if (ready) {
      this.draw(layer);
    }
    gl.bindFramebuffer(gl.READ_FRAMEBUFFER, layer.scene);
    gl.bindFramebuffer(gl.DRAW_FRAMEBUFFER, this.prior);
    gl.blitFramebuffer(0, 0, width, height, 0, 0, width, height,
      gl.COLOR_BUFFER_BIT | gl.DEPTH_BUFFER_BIT, gl.NEAREST);
    this.signature = renderKey;
    if (ready) {
      return {color: this.output, stage: 'static-depth-check'};
    }
    return {color: layer.color, stage: 'first-or-reset'};
  }

  draw(layer) {
    const gl = this.gl;
    gl.bindFramebuffer(gl.FRAMEBUFFER, this.target);
    gl.viewport(0, 0, ...layer.size);
    gl.useProgram(this.program);
    layer.sampler(this.fields.sourceColor, 0, layer.color);
    layer.sampler(this.fields.sourceDepth, 1, layer.depth);
    layer.sampler(this.fields.historyColor, 2, this.color);
    layer.sampler(this.fields.historyDepth, 3, this.depth);
    gl.uniform2i(this.fields.inputSize, ...layer.size);
    gl.drawArrays(gl.TRIANGLES, 0, 3);
  }
}
