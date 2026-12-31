// 【模块职责】用 WebGL 天空球管线与 2D 零分配降级绘制主城天色，管理断链复活与显存句柄。
// 【上游入口与下游输出】参数取自既有 Java 城镇时钟，渲染至画布并返回中文气象摘要。
// 【线程模型与不变量】主线程同步绘制与事件驱动自愈，黑夜不用白昼散射，释放后活跃句柄归零。
// 【安全修改指南】保持 WebGL 与 2D 同源 Perez 公式，修改后运行 node test_l177_webgl_recovery.mjs。
const tau = 2 * Math.PI;
const cap = (x) => Math.max(0, Math.min(1, x));
const NIGHT_RGB = [0.018, 0.03, 0.067];
const TOP_RGB = [0.14, 0.3, 0.53];
const LOW_RGB = [0.61, 0.57, 0.49];
const FULLSCREEN_TRIANGLE = new Float32Array([-1, -1, 3, -1, -1, 3]);
const GL_ATTRS = { alpha: false, antialias: false, depth: false, stencil: false, preserveDrawingBuffer: true };
const DELETERS = {
  vertexArray: "deleteVertexArray",
  framebuffer: "deleteFramebuffer",
  texture: "deleteTexture",
  buffer: "deleteBuffer",
  program: "deleteProgram",
  shader: "deleteShader",
};
const chinese = { SUNNY: "晴", OVERCAST: "阴", RAIN: "雨", STORM: "雷雨", SNOW: "雪", AURORA: "极光" };
const haze = { SUNNY: 2.4, OVERCAST: 5.0, RAIN: 6.0, STORM: 7.0, SNOW: 4.2, AURORA: 3.0 };
export const RENDERER_STATES = Object.freeze({ READY: "READY", LOST: "LOST", DISPOSED: "DISPOSED" });

export const SKY_SHADERS = Object.freeze({
  vertex: `attribute vec2 a_pos;
void main() { gl_Position = vec4(a_pos, 0.0, 1.0); }`,
  fragment: `#ifdef GL_FRAGMENT_PRECISION_HIGH
precision highp float;
#else
precision mediump float;
#endif
uniform vec2 u_res;
uniform float u_sunRad;
uniform float u_azSun;
uniform float u_turbidity;
uniform vec3 u_tint;
const float TAU = 6.283185307179586;
const vec3 NIGHT = vec3(0.018, 0.03, 0.067);
const vec3 TOP = vec3(0.14, 0.3, 0.53);
const vec3 LOW = vec3(0.61, 0.57, 0.49);
float perez(float mu, float g, float t) {
  float c0 = 0.1787 * t - 1.463;
  float c1 = -0.3554 * t + 0.4275;
  float c2 = -0.0227 * t + 5.3251;
  float c3 = 0.1206 * t - 2.5771;
  float c4 = -0.067 * t + 0.3703;
  float cg = cos(g);
  return (1.0 + c0 * exp(c1 / max(0.015, mu))) * (1.0 + c2 * exp(c3 * g) + c4 * cg * cg);
}
void main() {
  float mu = clamp(gl_FragCoord.y / u_res.y, 0.0, 1.0);
  float az = (gl_FragCoord.x * TAU) / u_res.x;
  float sy = sin(u_sunRad);
  float dusk = clamp((sy + 0.13) / 0.24, 0.0, 1.0);
  vec3 linear = NIGHT;
  if (dusk > 0.0) {
    float y = max(0.0, sy);
    float a = acos(clamp(y, 0.0, 1.0));
    float sx = cos(u_sunRad);
    float d = mu * y + sqrt(max(0.0, 1.0 - mu * mu)) * sx * cos(az - u_azSun);
    float field = 1.0;
    if (u_sunRad > 0.0) {
      field = perez(mu, acos(clamp(d, -1.0, 1.0)), u_turbidity) / perez(1.0, a, u_turbidity);
    }
    vec3 base = mix(LOW, TOP, mu) * (0.5 + 1.5 * u_tint) * max(0.1, field);
    linear = (1.0 - dusk) * NIGHT + (dusk * base) / (1.0 + base);
  }
  gl_FragColor = vec4(pow(clamp(linear, 0.0, 1.0), vec3(1.0 / 2.2)), 1.0);
}`,
});

function distribution(mu, g, c) {
  return (
    (1 + c[0] * Math.exp(c[1] / Math.max(0.015, mu))) *
    (1 + c[2] * Math.exp(c[3] * g) + c[4] * Math.cos(g) ** 2)
  );
}

function params(t) {
  return [0.1787 * t - 1.463, -0.3554 * t + 0.4275, -0.0227 * t + 5.3251, 0.1206 * t - 2.5771, -0.067 * t + 0.3703];
}

export function sample(mu, az, hr, deg, weather, tint) {
  const s = (deg * Math.PI) / 180;
  const sy = Math.sin(s);
  const sx = Math.cos(s);
  const azSun = ((hr - 6) * tau) / 24;
  const dusk = cap((sy + 0.13) / 0.24);
  if (dusk === 0) {
    return NIGHT_RGB;
  }
  const c = params(haze[weather]);
  const y = Math.max(0, sy);
  const a = Math.acos(cap(y));
  const dot = mu * y + Math.sqrt(1 - mu * mu) * sx * Math.cos(az - azSun);
  const field = s > 0 ? distribution(mu, Math.acos(Math.min(1, Math.max(-1, dot))), c) / distribution(1, a, c) : 1;
  return TOP_RGB.map((color, i) => {
    const base = (color * mu + LOW_RGB[i] * (1 - mu)) * (0.5 + 1.5 * tint[i]) * Math.max(0.1, field);
    return (1 - dusk) * NIGHT_RGB[i] + (dusk * base) / (1 + base);
  });
}

export function formatCaption(row) {
  const [, hr, deg, w, wet] = row;
  return `${hr.toFixed(2)} 时 · ${chinese[w]} · 太阳 ${deg.toFixed(1)}° · 地面湿度 ${wet.toFixed(2)}`;
}

export class ResourceTracker {
  constructor() {
    this.sets = { program: new Set(), shader: new Set(), buffer: new Set(), texture: new Set(), framebuffer: new Set(), vertexArray: new Set() };
    this.createdTotal = 0;
    this.deletedTotal = 0;
  }
  track(kind, handle) {
    if (handle && this.sets[kind]) {
      this.sets[kind].add(handle);
      this.createdTotal += 1;
    }
    return handle;
  }
  release(gl, kind, handle) {
    const bucket = this.sets[kind];
    if (!handle || !bucket || !bucket.has(handle)) return;
    const fn = DELETERS[kind];
    if (gl && typeof gl[fn] === "function") gl[fn](handle);
    bucket.delete(handle);
    this.deletedTotal += 1;
  }
  releaseAll(gl) {
    for (const kind of Object.keys(DELETERS)) {
      const bucket = this.sets[kind];
      const fn = DELETERS[kind];
      for (const handle of bucket) {
        if (gl && typeof gl[fn] === "function") gl[fn](handle);
        this.deletedTotal += 1;
      }
      bucket.clear();
    }
  }
  clearLost() {
    for (const bucket of Object.values(this.sets)) bucket.clear();
  }
  getStats() {
    const s = this.sets;
    const totalLive = s.program.size + s.shader.size + s.buffer.size + s.texture.size + s.framebuffer.size + s.vertexArray.size;
    return Object.freeze({
      program: s.program.size, shader: s.shader.size, buffer: s.buffer.size,
      texture: s.texture.size, framebuffer: s.framebuffer.size, vertexArray: s.vertexArray.size,
      totalLive, createdTotal: this.createdTotal, deletedTotal: this.deletedTotal,
    });
  }
}

function tryGetWebGL(canvas) {
  for (const kind of ["webgl2", "webgl"]) {
    try {
      const gl = canvas.getContext(kind, GL_ATTRS);
      if (gl) {
        return { gl, mode: kind };
      }
    } catch (error) {
      if (!error) {
        return null;
      }
    }
  }
  return null;
}

function compileShader(gl, tracker, type, source) {
  const shader = tracker.track("shader", gl.createShader(type));
  if (!shader) {
    throw new Error("无法分配 WebGL 着色器句柄");
  }
  gl.shaderSource(shader, source);
  gl.compileShader(shader);
  if (!gl.getShaderParameter(shader, gl.COMPILE_STATUS)) {
    const info = gl.getShaderInfoLog(shader) || "compile error";
    tracker.release(gl, "shader", shader);
    throw new Error("WebGL 着色器编译失败: " + info);
  }
  return shader;
}

function buildPipeline(gl, tracker) {
  const vs = compileShader(gl, tracker, gl.VERTEX_SHADER, SKY_SHADERS.vertex);
  const fs = compileShader(gl, tracker, gl.FRAGMENT_SHADER, SKY_SHADERS.fragment);
  const program = tracker.track("program", gl.createProgram());
  if (!program) {
    tracker.release(gl, "shader", vs);
    tracker.release(gl, "shader", fs);
    throw new Error("无法分配 WebGL 程序句柄");
  }
  gl.attachShader(program, vs);
  gl.attachShader(program, fs);
  gl.linkProgram(program);
  if (typeof gl.detachShader === "function") {
    gl.detachShader(program, vs);
    gl.detachShader(program, fs);
  }
  tracker.release(gl, "shader", vs);
  tracker.release(gl, "shader", fs);
  if (!gl.getProgramParameter(program, gl.LINK_STATUS)) {
    const info = gl.getProgramInfoLog(program) || "link error";
    tracker.release(gl, "program", program);
    throw new Error("WebGL 程序链接失败: " + info);
  }
  return attachGeometry(gl, tracker, program);
}

function attachGeometry(gl, tracker, program) {
  const vbo = tracker.track("buffer", gl.createBuffer());
  if (!vbo) {
    tracker.release(gl, "program", program);
    throw new Error("无法分配 WebGL 顶点缓冲");
  }
  const posLoc = gl.getAttribLocation(program, "a_pos");
  let vao = null;
  if (typeof gl.createVertexArray === "function") {
    vao = tracker.track("vertexArray", gl.createVertexArray());
    gl.bindVertexArray(vao);
  }
  gl.bindBuffer(gl.ARRAY_BUFFER, vbo);
  gl.bufferData(gl.ARRAY_BUFFER, FULLSCREEN_TRIANGLE, gl.STATIC_DRAW);
  gl.enableVertexAttribArray(posLoc);
  gl.vertexAttribPointer(posLoc, 2, gl.FLOAT, false, 0, 0);
  if (vao && typeof gl.bindVertexArray === "function") {
    gl.bindVertexArray(null);
  }
  return {
    program,
    vbo,
    vao,
    posLoc,
    uniforms: {
      res: gl.getUniformLocation(program, "u_res"),
      sunRad: gl.getUniformLocation(program, "u_sunRad"),
      azSun: gl.getUniformLocation(program, "u_azSun"),
      turbidity: gl.getUniformLocation(program, "u_turbidity"),
      tint: gl.getUniformLocation(program, "u_tint"),
    },
  };
}

function drawWebGLFrame(gl, pipe, canvas, row) {
  const [, hr, deg, w, , r, g, b] = row;
  gl.viewport(0, 0, canvas.width, canvas.height);
  gl.useProgram(pipe.program);
  if (pipe.vao && typeof gl.bindVertexArray === "function") {
    gl.bindVertexArray(pipe.vao);
  } else {
    gl.bindBuffer(gl.ARRAY_BUFFER, pipe.vbo);
    gl.enableVertexAttribArray(pipe.posLoc);
    gl.vertexAttribPointer(pipe.posLoc, 2, gl.FLOAT, false, 0, 0);
  }
  gl.uniform2f(pipe.uniforms.res, canvas.width, canvas.height);
  gl.uniform1f(pipe.uniforms.sunRad, (deg * Math.PI) / 180);
  gl.uniform1f(pipe.uniforms.azSun, ((hr - 6) * tau) / 24);
  gl.uniform1f(pipe.uniforms.turbidity, haze[w]);
  gl.uniform3f(pipe.uniforms.tint, r, g, b);
  gl.drawArrays(gl.TRIANGLES, 0, 3);
}

function draw2DFrame(ctx, img, row) {
  const [, hr, deg, w, , ...rgb] = row;
  const { width: cw, height: ch, data } = img;
  for (let y = 0; y < ch; y++) {
    const mu = 1 - (y + 0.5) / ch;
    for (let x = 0; x < cw; x++) {
      const v = sample(mu, ((x + 0.5) * tau) / cw, hr, deg, w, rgb);
      const off = (y * cw + x) * 4;
      data[off] = Math.round(255 * cap(v[0]) ** (1 / 2.2));
      data[off + 1] = Math.round(255 * cap(v[1]) ** (1 / 2.2));
      data[off + 2] = Math.round(255 * cap(v[2]) ** (1 / 2.2));
      data[off + 3] = 255;
    }
  }
  ctx.putImageData(img, 0, 0);
}

const canvasRenderers = new WeakMap();

class SkyRenderer {
  constructor(canvas, options = {}) {
    Object.assign(this, {
      canvas, tracker: new ResourceTracker(),
      onStatusChange: options.onStatusChange || null,
      raf: options.raf || globalThis.requestAnimationFrame || null,
      caf: options.caf || globalThis.cancelAnimationFrame || null,
      state: RENDERER_STATES.READY, mode: "2d", gl: null, pipe: null,
      ctx2d: null, cachedImg: null, lastRow: null, rafId: null, listenersBound: false,
      counters: { lostCount: 0, restoredCount: 0, restoredFrameCount: 0, drawCount: 0, createImageDataCount: 0 },
    });
    this.onLost = (event) => this.handleContextLost(event);
    this.onRestored = () => this.handleContextRestored();
    this.initBackend();
  }
  cancelPendingFrame() {
    if (this.rafId !== null && this.caf) this.caf(this.rafId);
    this.rafId = null;
  }
  notify(nextState, detail) {
    if (this.onStatusChange) this.onStatusChange(nextState, detail);
  }
  initBackend() {
    const found = tryGetWebGL(this.canvas);
    if (found) {
      try {
        this.pipe = buildPipeline(found.gl, this.tracker);
        this.gl = found.gl;
        this.mode = found.mode;
        this.canvas.addEventListener("webglcontextlost", this.onLost);
        this.canvas.addEventListener("webglcontextrestored", this.onRestored);
        this.listenersBound = true;
        return;
      } catch (error) {
        this.tracker.releaseAll(found.gl);
        this.pipe = null;
        this.gl = null;
        this.notify(this.state, { fallbackReason: error.message });
      }
    }
    this.mode = "2d";
    this.ctx2d = this.canvas.getContext("2d");
  }
  handleContextLost(event) {
    if (this.state === RENDERER_STATES.DISPOSED) return;
    if (event && typeof event.preventDefault === "function") event.preventDefault();
    this.cancelPendingFrame();
    this.state = RENDERER_STATES.LOST;
    this.tracker.clearLost();
    this.pipe = null;
    this.counters.lostCount += 1;
    this.notify(this.state, { lostCount: this.counters.lostCount });
  }
  handleContextRestored() {
    if (this.state === RENDERER_STATES.DISPOSED || !this.gl) return;
    this.tracker.releaseAll(this.gl);
    this.pipe = buildPipeline(this.gl, this.tracker);
    this.state = RENDERER_STATES.READY;
    this.counters.restoredCount += 1;
    this.notify(this.state, { restored: true, restoredCount: this.counters.restoredCount });
    if (this.lastRow) {
      this.render(this.lastRow);
      this.counters.restoredFrameCount += 1;
    }
  }
  render(row) {
    this.lastRow = row;
    this.cancelPendingFrame();
    const caption = formatCaption(row);
    if (this.state !== RENDERER_STATES.READY) return caption;
    if (this.mode !== "2d") {
      if (!this.gl || !this.pipe || (this.gl.isContextLost && this.gl.isContextLost())) return caption;
      drawWebGLFrame(this.gl, this.pipe, this.canvas, row);
      this.counters.drawCount += 1;
      return caption;
    }
    return this.render2D(row, caption);
  }
  render2D(row, caption) {
    if (!this.ctx2d) return caption;
    const { width: cw, height: ch } = this.canvas;
    if (!this.cachedImg || this.cachedImg.width !== cw || this.cachedImg.height !== ch) {
      this.cachedImg = this.ctx2d.createImageData(cw, ch);
      this.counters.createImageDataCount += 1;
    }
    draw2DFrame(this.ctx2d, this.cachedImg, row);
    this.counters.drawCount += 1;
    return caption;
  }
  scheduleRender(row) {
    this.lastRow = row;
    if (this.state !== RENDERER_STATES.READY) return formatCaption(row);
    this.cancelPendingFrame();
    if (!this.raf) return this.render(row);
    this.rafId = this.raf(() => {
      this.rafId = null;
      if (this.state === RENDERER_STATES.READY && this.lastRow) this.render(this.lastRow);
    });
    return formatCaption(row);
  }
  dispose() {
    if (this.state === RENDERER_STATES.DISPOSED) return;
    this.cancelPendingFrame();
    this.state = RENDERER_STATES.DISPOSED;
    if (this.listenersBound) {
      this.canvas.removeEventListener("webglcontextlost", this.onLost);
      this.canvas.removeEventListener("webglcontextrestored", this.onRestored);
      this.listenersBound = false;
    }
    if (this.gl) this.tracker.releaseAll(this.gl);
    else this.tracker.clearLost();
    Object.assign(this, { gl: null, pipe: null, ctx2d: null, cachedImg: null, lastRow: null });
    if (canvasRenderers.get(this.canvas) === this) canvasRenderers.delete(this.canvas);
    this.notify(this.state, { disposed: true });
  }
  getState() { return this.state; }
  getMode() { return this.mode; }
  getResourceStats() { return this.tracker.getStats(); }
  getRecoveryStats() { return Object.freeze({ ...this.counters }); }
}

export function createSkyRenderer(canvas, options = {}) {
  return new SkyRenderer(canvas, options);
}

export function getSkyRenderer(canvas) {
  let renderer = canvasRenderers.get(canvas);
  if (!renderer || renderer.getState() === RENDERER_STATES.DISPOSED) {
    renderer = createSkyRenderer(canvas);
    canvasRenderers.set(canvas, renderer);
  }
  return renderer;
}

export function disposeSkyRenderer(canvas) {
  const renderer = canvasRenderers.get(canvas);
  if (renderer) {
    renderer.dispose();
  }
}

export function paint(canvas, row) {
  return getSkyRenderer(canvas).render(row);
}
