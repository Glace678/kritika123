// 【模块职责】对 life.js 的矩阵消毒闸门、数学有限数守卫及 WebGL 上传屏障执行自动化混沌测试。
// 【上游入口与下游输出】Node 直接加载生产模块 life.js，输出 8 类脏输入与千人级实例压测结论。
// 【线程模型与不变量】无窗口、无网络、确定性伪随机种子，确保结果完全可复现。
// 【安全修改指南】保留 8 类基线脏输入、正常参数逐比特对照与 1000 实例 10% 脏矩阵压测。
import assert from 'node:assert/strict';
import {readFile} from 'node:fs/promises';

async function loadLifeModule() {
  const lifeUrl = new URL('./life.js', import.meta.url);
  const opticsUrl = new URL('./zenith_optics.js', import.meta.url).href;
  const raw = await readFile(lifeUrl, 'utf8');
  const patched = raw.replace("'/zenith-optics.js'", JSON.stringify(opticsUrl));
  const encoded = Buffer.from(patched, 'utf8').toString('base64');
  return import('data:text/javascript;base64,' + encoded);
}

function countNonFinite(values) {
  let bad = 0;
  for (let i = 0; i < values.length; i += 1) {
    if (!Number.isFinite(values[i])) {
      bad += 1;
    }
  }
  return bad;
}

function mulberry32(seed) {
  let state = seed >>> 0;
  return () => {
    state = (state + 0x6D2B79F5) >>> 0;
    let t = Math.imul(state ^ (state >>> 15), 1 | state);
    t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t;
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
}

function makeCleanMat4(rng) {
  const angle = (rng() - 0.5) * Math.PI * 2;
  const c = Math.cos(angle);
  const s = Math.sin(angle);
  const scale = 0.5 + rng() * 2.0;
  const tx = (rng() - 0.5) * 500;
  const ty = (rng() - 0.5) * 500;
  const tz = (rng() - 0.5) * 500;
  return new Float32Array([
    c * scale, s * scale, 0, 0,
    -s * scale, c * scale, 0, 0,
    0, 0, scale, 0,
    tx, ty, tz, 1,
  ]);
}

function makeDirtyMat4(kind) {
  const m = new Float32Array([
    1, 0, 0, 0,
    0, 1, 0, 0,
    0, 0, 1, 0,
    10, 20, 30, 1,
  ]);
  const variant = kind % 6;
  if (variant === 0) {
    m[0] = Number.NaN;
  } else if (variant === 1) {
    m[5] = Number.POSITIVE_INFINITY;
  } else if (variant === 2) {
    m[10] = Number.NEGATIVE_INFINITY;
  } else if (variant === 3) {
    m[0] = 0;
    m[5] = 0;
    m[10] = 0;
  } else if (variant === 4) {
    m[12] = 1e12;
  } else {
    m[15] = 2;
  }
  return m;
}

function testBaselineDirtyInputs(api) {
  const springCases = [
    api.spring(0.2, 2.0, 13, 1.0, 0.06),
    api.spring(0.2, 2.0, 13, 1.8, 0.06),
    api.spring(0.2, 2.0, 0, 0.47, 0.06),
    api.spring(Number.NaN, 2.0, 13, 0.47, 0.06),
  ];
  assert.equal(countNonFinite(springCases), 0, 'spring dirty inputs leaked non-finite');

  const skinCases = [
    api.skin([Number.NaN, 0.2], [0, 1], 0.5, 0.1),
    api.skin([0.2, Number.POSITIVE_INFINITY], [0, 1], 0.5, Number.NaN),
  ];
  for (const out of skinCases) {
    assert.equal(out.length, 2);
    assert.equal(countNonFinite(out), 0, 'skin dirty inputs leaked non-finite');
  }

  const meshNan = api.mesh(Number.NaN, 0, true);
  const meshInf = api.mesh(0, Number.POSITIVE_INFINITY, true);
  assert.equal(meshNan.length, 90);
  assert.equal(meshInf.length, 90);
  assert.equal(countNonFinite(meshNan), 0, 'mesh(NaN) leaked non-finite');
  assert.equal(countNonFinite(meshInf), 0, 'mesh(0, Infinity) leaked non-finite');

  assert.throws(() => api.skin([0, 0], [0, 2], 0.5, 0), /未知骨索引或权重/);
  assert.throws(() => api.skin([0, 0], [0, 1], Number.NaN, 0), /未知骨索引或权重/);
}

function testNormalEquivalence(api) {
  const refSpring = (time, speed, rate, damping, initial = 0) => {
    const decay = rate * damping;
    const frequency = rate * Math.sqrt(1 - damping * damping);
    const envelope = Math.exp(-decay * time);
    const sineTerm = (speed + decay * initial) / frequency;
    return envelope * (initial * Math.cos(frequency * time) + sineTerm * Math.sin(frequency * time));
  };
  for (const t of [0, 0.05, 0.18, 0.5, 1.25]) {
    const actual = api.spring(t, 4.2, 13, 0.47, 0.12);
    const expected = refSpring(t, 4.2, 13, 0.47, 0.12);
    assert.equal(actual, expected, 'spring normal output drifted');
  }
  const posed = api.skin([-0.36, 0.44], [0, 1], 0.42, 0.15);
  const dx = -0.36;
  const dy = 0.44 - (-0.12);
  const rx = dx * Math.cos(0.15) - dy * Math.sin(0.15);
  const ry = -0.12 + dx * Math.sin(0.15) + dy * Math.cos(0.15);
  assert.equal(posed[0], -0.36 * 0.58 + rx * 0.42);
  assert.equal(posed[1], 0.44 * 0.58 + ry * 0.42);

  const cleanMesh = api.mesh(0.12, -0.25, true);
  assert.equal(cleanMesh.length, 90);
  assert.equal(countNonFinite(cleanMesh), 0);
}

function testSingleAndNormalMatrices(api) {
  const goodMat4 = makeCleanMat4(mulberry32(7));
  const resGood = api.sanitizeTransformMatrix(goodMat4);
  assert.equal(resGood.droppedCount, 0);
  assert.equal(resGood.sanitizedCount, 0);
  assert.deepEqual(resGood.sanitized, goodMat4);

  const badMat4 = makeDirtyMat4(3);
  const resCull = api.sanitizeTransformMatrix(badMat4, {mode: 'cull'});
  assert.equal(resCull.sanitized, null);
  assert.equal(resCull.droppedCount, 1);
  assert.equal(resCull.sanitizedCount, 0);

  const resId = api.sanitizeTransformMatrix(badMat4, {mode: 'identity'});
  assert.equal(resId.droppedCount, 0);
  assert.equal(resId.sanitizedCount, 1);
  assert.equal(resId.sanitized[0], 1);
  assert.equal(resId.sanitized[15], 1);

  const goodMat3 = new Float32Array([1, 0, 0, 0, 2, 0, 0, 0, 1]);
  assert.deepEqual(api.sanitizeNormalMatrix(goodMat3).sanitized, goodMat3);
  const badMat3 = new Float32Array([0, 0, 0, 0, 1, 0, 0, 0, 1]);
  assert.equal(api.sanitizeNormalMatrix(badMat3).droppedCount, 1);
  assert.equal(api.sanitizeNormalMatrix(badMat3, {mode: 'identity'}).sanitizedCount, 1);
  assert.throws(() => api.sanitizeTransformMatrix(goodMat4, {mode: 'invalid'}), RangeError);
}

function buildChaosFixture(totalCount, dirtyCount) {
  const rng = mulberry32(1832026);
  const dirtyIndices = new Set();
  while (dirtyIndices.size < dirtyCount) {
    dirtyIndices.add(Math.floor(rng() * totalCount));
  }
  const mixed = new Float32Array(totalCount * 16);
  const cleanControl = new Float32Array((totalCount - dirtyCount) * 16);
  let cleanCursor = 0;
  let dirtyKind = 0;
  for (let i = 0; i < totalCount; i += 1) {
    if (dirtyIndices.has(i)) {
      mixed.set(makeDirtyMat4(dirtyKind), i * 16);
      dirtyKind += 1;
    } else {
      const m = makeCleanMat4(rng);
      mixed.set(m, i * 16);
      cleanControl.set(m, cleanCursor * 16);
      cleanCursor += 1;
    }
  }
  return {mixed, cleanControl, dirtyIndices};
}

function testThousandInstanceChaos(api) {
  const totalCount = 1000;
  const dirtyCount = 100;
  const {mixed, cleanControl, dirtyIndices} = buildChaosFixture(totalCount, dirtyCount);

  const culled = api.sanitizeInstanceMatrices(mixed, {mode: 'cull'});
  assert.equal(culled.droppedCount, dirtyCount);
  assert.equal(culled.sanitizedCount, 0);
  assert.equal(culled.sanitized.length, (totalCount - dirtyCount) * 16);
  assert.equal(countNonFinite(culled.sanitized), 0);
  assert.deepEqual(culled.sanitized, cleanControl, 'cull mode altered clean instance bytes');

  const identityRes = api.sanitizeInstanceMatrices(mixed, {mode: 'identity'});
  assert.equal(identityRes.droppedCount, 0);
  assert.equal(identityRes.sanitizedCount, dirtyCount);
  assert.equal(identityRes.sanitized.length, totalCount * 16);
  assert.equal(countNonFinite(identityRes.sanitized), 0);

  const identity = new Float32Array([1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1]);
  let cleanCursor = 0;
  for (let i = 0; i < totalCount; i += 1) {
    const slice = identityRes.sanitized.subarray(i * 16, (i + 1) * 16);
    if (dirtyIndices.has(i)) {
      assert.deepEqual(slice, identity);
    } else {
      const expected = cleanControl.subarray(cleanCursor * 16, (cleanCursor + 1) * 16);
      assert.deepEqual(slice, expected);
      cleanCursor += 1;
    }
  }
}

function testWebglUploadBarrier(api) {
  let uploaded = null;
  let drawCount = 0;
  const gl = {
    ARRAY_BUFFER: 34962,
    COLOR_BUFFER_BIT: 16384,
    COMPILE_STATUS: 35713,
    DYNAMIC_DRAW: 35048,
    FLOAT: 5126,
    FRAGMENT_SHADER: 35632,
    LINK_STATUS: 35714,
    TRIANGLES: 4,
    VERTEX_SHADER: 35633,
    createShader: () => ({}),
    deleteShader: () => {},
    shaderSource: () => {},
    compileShader: () => {},
    getShaderParameter: () => true,
    createProgram: () => ({}),
    attachShader: () => {},
    linkProgram: () => {},
    getProgramParameter: () => true,
    useProgram: () => {},
    createBuffer: () => ({}),
    bindBuffer: () => {},
    enableVertexAttribArray: () => {},
    vertexAttribPointer: () => {},
    clearColor: () => {},
    clear: () => {},
    bufferData: (_target, data) => {
      uploaded = data;
    },
    drawArrays: (_mode, _first, count) => {
      drawCount = count;
    },
    getError: () => 0,
  };
  const draw = api.renderer({getContext: () => gl});
  const dirtyVertices = new Float32Array([Number.NaN, 0.2, 1, 0, 0, 0.1, Number.POSITIVE_INFINITY, 0, 1, 0]);
  draw(dirtyVertices);
  assert.ok(uploaded instanceof Float32Array);
  assert.equal(countNonFinite(uploaded), 0, 'WebGL bufferData received non-finite vertex data');
  assert.equal(drawCount, 2);
  assert.equal(gl.getError(), 0);
}

const api = await loadLifeModule();
testBaselineDirtyInputs(api);
testNormalEquivalence(api);
testSingleAndNormalMatrices(api);
testThousandInstanceChaos(api);
testWebglUploadBarrier(api);
console.log('l183_matrix_sanitizer: 8/8 dirty inputs sanitized, 1000-instance 10% chaos passed with 0 leaks');
