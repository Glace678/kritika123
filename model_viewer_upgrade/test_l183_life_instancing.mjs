// 【模块职责】用 Node 压测 life.js 的 WebGL2 实例化渲染与 DrawCall 硬预算闸门。
// 【上游入口与下游输出】通过 Node 内置模块钩子加载 life.js，模拟 WebGL2 上下文并输出 JSON 核验结果。
// 【线程模型与不变量】单进程同步执行，零外部 npm 依赖，验证 100/500/1000/2000 实例常量 DrawCall 与超限封顶。
// 【安全修改指南（供人类与轻量 AI 阅读）】修改 life.js 实例化逻辑后运行 node model_viewer_upgrade/test_l183_life_instancing.mjs。

import assert from 'node:assert/strict';
import {register} from 'node:module';

const opticsUrl = new URL('./zenith_optics.js', import.meta.url).href;
const loaderSource = `
export async function resolve(specifier, context, nextResolve) {
  if (specifier === '/zenith-optics.js') {
    return {shortCircuit: true, url: ${JSON.stringify(opticsUrl)}};
  }
  return nextResolve(specifier, context);
}
`;
register('data:text/javascript,' + encodeURIComponent(loaderSource));

const life = await import(new URL('./life.js', import.meta.url).href);

function createMockWebGL2() {
  const state = {
    divisors: new Map(),
    drawCalls: [],
    legacyDrawArraysCalls: 0,
    buffersUploaded: [],
    errorCode: 0,
  };
  let nextId = 1;
  const gl = {
    VERTEX_SHADER: 0x8b31,
    FRAGMENT_SHADER: 0x8b30,
    COMPILE_STATUS: 0x8b81,
    LINK_STATUS: 0x8b82,
    ARRAY_BUFFER: 0x8892,
    FLOAT: 0x1406,
    COLOR_BUFFER_BIT: 0x4000,
    DYNAMIC_DRAW: 0x88e8,
    TRIANGLES: 0x0004,
    NO_ERROR: 0,
    createProgram: () => ({id: nextId++}),
    createShader: kind => ({id: nextId++, kind}),
    shaderSource: () => {},
    compileShader: () => {},
    getShaderParameter: () => true,
    getShaderInfoLog: () => '',
    attachShader: () => {},
    linkProgram: () => {},
    getProgramParameter: () => true,
    getProgramInfoLog: () => '',
    deleteShader: () => {},
    useProgram: () => {},
    createVertexArray: () => ({id: nextId++}),
    bindVertexArray: () => {},
    createBuffer: () => ({id: nextId++}),
    bindBuffer: () => {},
    enableVertexAttribArray: () => {},
    vertexAttribPointer: () => {},
    vertexAttribDivisor: (index, divisor) => {
      state.divisors.set(index, divisor);
    },
    clearColor: () => {},
    clear: () => {},
    bufferData: (_target, data) => {
      state.buffersUploaded.push(data.byteLength);
    },
    drawArrays: () => {
      state.legacyDrawArraysCalls += 1;
    },
    drawArraysInstanced: (mode, first, count, instanceCount) => {
      state.drawCalls.push({mode, first, count, instanceCount});
    },
    getError: () => state.errorCode,
  };
  const canvas = {
    getContext(kind) {
      return kind === 'webgl2' ? gl : null;
    },
  };
  return {canvas, gl, state};
}

function testSingleCharacterBackwardCompat() {
  const {canvas, gl, state} = createMockWebGL2();
  const draw = life.renderer(canvas);
  const verts = life.mesh(0.05, 0.02, true);
  const stats = draw(verts);
  assert.equal(state.divisors.get(2), 1);
  assert.equal(state.divisors.get(3), 1);
  assert.equal(state.divisors.get(4), 1);
  assert.equal(state.divisors.get(5), 1);
  assert.equal(state.legacyDrawArraysCalls, 0);
  assert.equal(state.drawCalls.length, 1);
  assert.equal(state.drawCalls[0].instanceCount, 1);
  assert.equal(state.drawCalls[0].count, verts.length / 5);
  assert.equal(stats.drawCalls, 1);
  assert.equal(stats.totalInstances, 1);
  assert.equal(stats.budgetExceeded, false);
  assert.equal(gl.getError(), gl.NO_ERROR);
}

function testCrowdConstantDrawCalls() {
  const {canvas, gl, state} = createMockWebGL2();
  const draw = life.renderer(canvas, {maxDrawCalls: 16});
  const verts = life.mesh(0.04, 0.01, true);
  const scales = [100, 500, 1000, 2000];
  const results = {};
  for (const n of scales) {
    state.drawCalls.length = 0;
    const crowd = life.buildCrowdGrid(n, 'mat_town', 'bones:0..69');
    const stats = draw(crowd, verts);
    assert.equal(state.drawCalls.length, 1, `expected 1 drawcall for ${n} instances`);
    assert.equal(state.drawCalls[0].instanceCount, n);
    assert.equal(stats.drawCalls, 1);
    assert.equal(stats.totalInstances, n);
    assert.equal(stats.renderedInstances, n);
    assert.equal(stats.truncatedBatches, 0);
    assert.equal(stats.budgetExceeded, false);
    assert.equal(gl.getError(), gl.NO_ERROR);
    results[n] = stats.drawCalls;
  }
  return results;
}

function testBudgetHardGateTruncation() {
  const {canvas, gl, state} = createMockWebGL2();
  const draw = life.renderer(canvas, {maxDrawCalls: 8});
  const verts = life.mesh(0, 0, false);
  const instances = [];
  for (let group = 0; group < 25; group++) {
    for (let k = 0; k < 50; k++) {
      instances.push({
        material: `mat_${group % 5}`,
        boneSignature: `bones_chunk_${group}`,
        x: (k - 25) * 0.02,
        y: (group - 12) * 0.05,
        scale: 0.1,
      });
    }
  }
  const stats = draw(instances, verts);
  assert.equal(state.drawCalls.length, 8);
  assert.equal(stats.drawCalls, 8);
  assert.equal(stats.totalBatches, 25);
  assert.equal(stats.truncatedBatches, 17);
  assert.equal(stats.truncatedKeys.length, 17);
  assert.equal(stats.totalInstances, 1250);
  assert.equal(stats.renderedInstances, 400);
  assert.equal(stats.droppedInstances, 850);
  assert.equal(stats.budget, 8);
  assert.equal(stats.budgetExceeded, true);
  assert.ok(stats.warnings.length > 0);
  assert.equal(gl.getError(), gl.NO_ERROR);
  return {
    totalBatches: stats.totalBatches,
    drawCalls: stats.drawCalls,
    truncatedBatches: stats.truncatedBatches,
    totalInstances: stats.totalInstances,
    renderedInstances: stats.renderedInstances,
  };
}

testSingleCharacterBackwardCompat();
const crowdDrawCalls = testCrowdConstantDrawCalls();
const budgetSummary = testBudgetHardGateTruncation();
console.log(JSON.stringify({ok: true, crowdDrawCalls, budgetSummary}));
