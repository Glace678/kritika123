// 【模块职责】验证 sky.js WebGL 天空球管线、20 次断链自愈、500 次重绘零泄漏与 2D 降级同源色差。
// 【上游入口与下游输出】直接导入 model_viewer_upgrade/p18_stage_atlas/sky.js 并输出结构化断言结果。
// 【线程模型与不变量】纯 Node ESM 同步执行，无外部依赖，结束后所有模拟句柄与监听器归零。
// 【安全修改指南】运行 node test_l177_webgl_recovery.mjs 复验，严禁放宽零泄漏或 ≤1 通道色差门禁。
import assert from "node:assert/strict";
import {
  createSkyRenderer,
  disposeSkyRenderer,
  getSkyRenderer,
  paint,
  RENDERER_STATES,
  ResourceTracker,
  sample,
  SKY_SHADERS,
} from "./model_viewer_upgrade/p18_stage_atlas/sky.js";

const WEATHERS = ["SUNNY", "OVERCAST", "RAIN", "STORM", "SNOW", "AURORA"];
const HAZE = { SUNNY: 2.4, OVERCAST: 5.0, RAIN: 6.0, STORM: 7.0, SNOW: 4.2, AURORA: 3.0 };

function makeSampleRow(idx) {
  const hr = (idx % 96) * 0.25;
  const deg = Math.sin(((hr - 6) * Math.PI) / 12) * 62;
  const weather = WEATHERS[idx % WEATHERS.length];
  const wet = weather === "RAIN" || weather === "STORM" ? 0.75 : 0.12;
  const tint = [0.62, 0.54, 0.48];
  return [idx * 45000, hr, deg, weather, wet, ...tint];
}

function createMockCanvas(width = 560, height = 96, contextProvider = () => null) {
  const listeners = new Map();
  return {
    width,
    height,
    getContext: (kind, attrs) => contextProvider(kind, attrs),
    addEventListener(type, fn) {
      if (!listeners.has(type)) {
        listeners.set(type, new Set());
      }
      listeners.get(type).add(fn);
    },
    removeEventListener(type, fn) {
      listeners.get(type)?.delete(fn);
    },
    dispatchEvent(event) {
      for (const fn of listeners.get(event.type) || []) {
        fn(event);
      }
      return !event.defaultPrevented;
    },
    listenerCount(type) {
      return listeners.get(type)?.size || 0;
    },
  };
}

function createMockGL(canvas, isWebGL2 = true) {
  let seq = 0;
  let lost = false;
  const live = {
    program: new Set(),
    shader: new Set(),
    buffer: new Set(),
    texture: new Set(),
    framebuffer: new Set(),
    vertexArray: new Set(),
  };
  const deleted = { program: 0, shader: 0, buffer: 0, texture: 0, framebuffer: 0, vertexArray: 0 };
  const stats = { drawCalls: 0, uniformWrites: 0, lostEvents: [] };
  const alloc = (kind) => {
    const h = { kind, id: ++seq };
    live[kind].add(h);
    return h;
  };
  const free = (kind, h) => {
    if (h && live[kind].delete(h)) {
      deleted[kind] += 1;
    }
  };
  const loseExt = {
    loseContext() {
      lost = true;
      for (const bucket of Object.values(live)) {
        bucket.clear();
      }
      const ev = { type: "webglcontextlost", defaultPrevented: false, preventDefault() { this.defaultPrevented = true; } };
      canvas.dispatchEvent(ev);
      stats.lostEvents.push(ev);
    },
    restoreContext() {
      lost = false;
      canvas.dispatchEvent({ type: "webglcontextrestored" });
    },
  };
  const gl = {
    VERTEX_SHADER: 0x8b31,
    FRAGMENT_SHADER: 0x8b30,
    COMPILE_STATUS: 0x8b81,
    LINK_STATUS: 0x8b82,
    ARRAY_BUFFER: 0x8892,
    STATIC_DRAW: 0x88e4,
    FLOAT: 0x1406,
    TRIANGLES: 0x0004,
    isContextLost: () => lost,
    getExtension: (name) => (name === "WEBGL_lose_context" ? loseExt : null),
    createShader: () => alloc("shader"),
    deleteShader: (h) => free("shader", h),
    shaderSource: () => {},
    compileShader: () => {},
    getShaderParameter: () => true,
    getShaderInfoLog: () => "",
    createProgram: () => alloc("program"),
    deleteProgram: (h) => free("program", h),
    attachShader: () => {},
    detachShader: () => {},
    linkProgram: () => {},
    getProgramParameter: () => true,
    getProgramInfoLog: () => "",
    createBuffer: () => alloc("buffer"),
    deleteBuffer: (h) => free("buffer", h),
    createTexture: () => alloc("texture"),
    deleteTexture: (h) => free("texture", h),
    createFramebuffer: () => alloc("framebuffer"),
    deleteFramebuffer: (h) => free("framebuffer", h),
    bindBuffer: () => {},
    bufferData: () => {},
    getAttribLocation: () => 0,
    enableVertexAttribArray: () => {},
    vertexAttribPointer: () => {},
    getUniformLocation: (_, name) => ({ name }),
    viewport: () => {},
    useProgram: () => {},
    uniform1f: () => { stats.uniformWrites += 1; },
    uniform2f: () => { stats.uniformWrites += 1; },
    uniform3f: () => { stats.uniformWrites += 1; },
    drawArrays: () => { stats.drawCalls += 1; },
  };
  if (isWebGL2) {
    gl.createVertexArray = () => alloc("vertexArray");
    gl.deleteVertexArray = (h) => free("vertexArray", h);
    gl.bindVertexArray = () => {};
  }
  return { gl, live, deleted, stats, loseExt };
}

function testContextRecoveryAnd500Redraws() {
  let mock = null;
  const cancelledRafs = [];
  let rafSeq = 0;
  const canvas = createMockCanvas(560, 96, (kind) => (kind === "webgl2" ? mock.gl : null));
  mock = createMockGL(canvas, true);
  const renderer = createSkyRenderer(canvas, {
    raf: () => ++rafSeq,
    caf: (id) => cancelledRafs.push(id),
  });

  assert.equal(renderer.getMode(), "webgl2");
  assert.equal(renderer.getState(), RENDERER_STATES.READY);
  assert.equal(canvas.listenerCount("webglcontextlost"), 1);
  assert.equal(canvas.listenerCount("webglcontextrestored"), 1);

  renderer.render(makeSampleRow(48));
  const baseline = renderer.getResourceStats();
  assert.equal(baseline.program, 1);
  assert.equal(baseline.buffer, 1);
  assert.equal(baseline.vertexArray, 1);
  assert.equal(baseline.shader, 0);
  assert.equal(baseline.texture, 0);
  assert.equal(baseline.framebuffer, 0);
  assert.equal(mock.stats.drawCalls, 1);

  for (let i = 1; i <= 20; i++) {
    renderer.scheduleRender(makeSampleRow(i));
    mock.loseExt.loseContext();
    assert.equal(mock.stats.lostEvents[i - 1].defaultPrevented, true, `cycle ${i}: preventDefault`);
    assert.equal(renderer.getState(), RENDERER_STATES.LOST, `cycle ${i}: LOST state`);
    assert.equal(renderer.getResourceStats().totalLive, 0, `cycle ${i}: live cleared on loss`);
    const drawsBeforeLostRender = mock.stats.drawCalls;
    renderer.render(makeSampleRow(i + 20));
    assert.equal(mock.stats.drawCalls, drawsBeforeLostRender, `cycle ${i}: no draw while LOST`);

    mock.loseExt.restoreContext();
    assert.equal(renderer.getState(), RENDERER_STATES.READY, `cycle ${i}: READY after restore`);
    assert.equal(mock.stats.drawCalls, drawsBeforeLostRender + 1, `cycle ${i}: first frame repainted`);
    const after = renderer.getResourceStats();
    for (const k of ["program", "shader", "buffer", "texture", "framebuffer", "vertexArray"]) {
      assert.equal(after[k] - baseline[k], 0, `cycle ${i}: net delta ${k} === 0`);
    }
  }
  assert.equal(cancelledRafs.length, 20);
  assert.equal(renderer.getRecoveryStats().lostCount, 20);
  assert.equal(renderer.getRecoveryStats().restoredCount, 20);
  assert.equal(renderer.getRecoveryStats().restoredFrameCount, 20);

  const drawsBefore500 = mock.stats.drawCalls;
  for (let i = 0; i < 500; i++) {
    renderer.render(makeSampleRow(i));
  }
  assert.equal(mock.stats.drawCalls, drawsBefore500 + 500);
  const after500 = renderer.getResourceStats();
  assert.equal(after500.totalLive - baseline.totalLive, 0);

  renderer.dispose();
  assert.equal(renderer.getState(), RENDERER_STATES.DISPOSED);
  assert.equal(renderer.getResourceStats().totalLive, 0);
  assert.equal(canvas.listenerCount("webglcontextlost"), 0);
  assert.equal(canvas.listenerCount("webglcontextrestored"), 0);
  for (const bucket of Object.values(mock.live)) {
    assert.equal(bucket.size, 0);
  }
  assert.ok(mock.deleted.program >= 1 && mock.deleted.buffer >= 1 && mock.deleted.vertexArray >= 1);
  renderer.dispose();
}

function testResourceTrackerAllSixKinds() {
  const canvas = createMockCanvas(16, 16);
  const mock = createMockGL(canvas, true);
  const tracker = new ResourceTracker();
  tracker.track("program", mock.gl.createProgram());
  tracker.track("shader", mock.gl.createShader());
  tracker.track("buffer", mock.gl.createBuffer());
  tracker.track("texture", mock.gl.createTexture());
  tracker.track("framebuffer", mock.gl.createFramebuffer());
  tracker.track("vertexArray", mock.gl.createVertexArray());
  assert.equal(tracker.getStats().totalLive, 6);
  tracker.releaseAll(mock.gl);
  assert.equal(tracker.getStats().totalLive, 0);
  for (const k of ["program", "shader", "buffer", "texture", "framebuffer", "vertexArray"]) {
    assert.equal(mock.deleted[k], 1, `delete ${k} called once`);
    assert.equal(mock.live[k].size, 0, `driver live ${k} === 0`);
  }
}

function testWebGL1And2DFallback() {
  let mock1 = null;
  const c1 = createMockCanvas(560, 96, (kind) => (kind === "webgl" ? mock1.gl : null));
  mock1 = createMockGL(c1, false);
  const r1 = createSkyRenderer(c1);
  assert.equal(r1.getMode(), "webgl");
  assert.equal(r1.getResourceStats().vertexArray, 0);
  r1.render(makeSampleRow(48));
  assert.equal(mock1.stats.drawCalls, 1);
  r1.dispose();
  assert.equal(r1.getResourceStats().totalLive, 0);

  let createImageDataCalls = 0;
  let putImageDataCalls = 0;
  const ctx2d = {
    createImageData(w, h) {
      createImageDataCalls += 1;
      return { width: w, height: h, data: new Uint8ClampedArray(w * h * 4) };
    },
    putImageData() {
      putImageDataCalls += 1;
    },
  };
  const c2 = createMockCanvas(560, 96, (kind) => (kind === "2d" ? ctx2d : null));
  for (let i = 0; i < 96; i++) {
    paint(c2, makeSampleRow(i));
  }
  const r2 = getSkyRenderer(c2);
  assert.equal(r2.getMode(), "2d");
  assert.equal(createImageDataCalls, 1, "2D fallback allocates ImageData exactly once across 96 frames");
  assert.equal(putImageDataCalls, 96);
  disposeSkyRenderer(c2);
  assert.equal(r2.getState(), RENDERER_STATES.DISPOSED);
}

function evalGlslHighpFragment(x, y, cw, ch, row) {
  const f = Math.fround;
  const [, hr, deg, weather, , tr, tg, tb] = row;
  const fragX = f(x + 0.5);
  const fragY = f(ch - (y + 0.5));
  const mu = f(Math.max(0, Math.min(1, f(fragY / f(ch)))));
  const az = f(f(fragX * f(6.283185307179586)) / f(cw));
  const sunRad = f((deg * Math.PI) / 180);
  const azSun = f(((hr - 6) * 2 * Math.PI) / 24);
  const t = f(HAZE[weather]);
  const sy = f(Math.sin(sunRad));
  const dusk = f(Math.max(0, Math.min(1, f(f(sy + f(0.13)) / f(0.24)))));
  const night = [f(0.018), f(0.03), f(0.067)];
  let linear = night;
  if (dusk > 0) {
    const perez = (m, g) => {
      const c0 = f(f(f(0.1787) * t) - f(1.463));
      const c1 = f(f(f(-0.3554) * t) + f(0.4275));
      const c2 = f(f(f(-0.0227) * t) + f(5.3251));
      const c3 = f(f(f(0.1206) * t) - f(2.5771));
      const c4 = f(f(f(-0.067) * t) + f(0.3703));
      const cg = f(Math.cos(g));
      const p1 = f(1 + f(c0 * f(Math.exp(f(c1 / Math.max(f(0.015), m))))));
      const p2 = f(1 + f(c2 * f(Math.exp(f(c3 * g)))) + f(c4 * f(cg * cg)));
      return f(p1 * p2);
    };
    const yv = Math.max(0, sy);
    const a = f(Math.acos(Math.max(0, Math.min(1, yv))));
    const sx = f(Math.cos(sunRad));
    const d = f(f(mu * yv) + f(f(Math.sqrt(Math.max(0, f(1 - f(mu * mu))))) * f(sx * f(Math.cos(f(az - azSun))))));
    const field = sunRad > 0 ? f(perez(mu, f(Math.acos(Math.max(-1, Math.min(1, d))))) / perez(1, a)) : 1;
    const low = [f(0.61), f(0.57), f(0.49)];
    const top = [f(0.14), f(0.3), f(0.53)];
    const tint = [f(tr), f(tg), f(tb)];
    linear = [0, 1, 2].map((k) => {
      const mix = f(low[k] * f(1 - mu) + top[k] * mu);
      const base = f(f(mix * f(f(0.5) + f(f(1.5) * tint[k]))) * Math.max(f(0.1), field));
      return f(f(f(1 - dusk) * night[k]) + f(f(dusk * base) / f(1 + base)));
    });
  }
  return linear.map((v) => Math.round(255 * f(Math.pow(Math.max(0, Math.min(1, v)), f(1 / 2.2)))));
}

function testSixWeatherParity() {
  assert.ok(SKY_SHADERS.fragment.includes("perez(") && SKY_SHADERS.fragment.includes("1.0 / 2.2"));
  const cw = 560;
  const ch = 96;
  let maxDiff = 0;
  const testHours = [2.0, 6.25, 12.0, 17.5];
  for (const weather of WEATHERS) {
    for (const hr of testHours) {
      const deg = Math.sin(((hr - 6) * Math.PI) / 12) * 58;
      const row = [0, hr, deg, weather, 0.3, 0.65, 0.55, 0.45];
      for (let y = 0; y < ch; y += 8) {
        const mu = 1 - (y + 0.5) / ch;
        for (let x = 0; x < cw; x += 20) {
          const v2d = sample(mu, ((x + 0.5) * 2 * Math.PI) / cw, hr, deg, weather, [0.65, 0.55, 0.45]);
          const rgb2d = v2d.map((c) => Math.round(255 * Math.max(0, Math.min(1, c)) ** (1 / 2.2)));
          const rgbGl = evalGlslHighpFragment(x, y, cw, ch, row);
          for (let k = 0; k < 3; k++) {
            maxDiff = Math.max(maxDiff, Math.abs(rgb2d[k] - rgbGl[k]));
          }
        }
      }
    }
  }
  assert.ok(maxDiff <= 1, `6-weather RGB max diff ${maxDiff} must be <= 1`);
  return maxDiff;
}

testContextRecoveryAnd500Redraws();
testResourceTrackerAllSixKinds();
testWebGL1And2DFallback();
const maxChannelDiff = testSixWeatherParity();
console.log(
  JSON.stringify({
    status: "PASS",
    recoveryCycles: "20/20",
    stageRedraws: 500,
    netHandleDelta: 0,
    fallback2DCreateImageDataCalls: 1,
    sixWeatherMaxChannelDiff: maxChannelDiff,
  }),
);
