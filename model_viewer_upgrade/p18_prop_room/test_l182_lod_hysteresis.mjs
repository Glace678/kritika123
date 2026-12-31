// 【模块职责】无 DOM 定向回归测试，验证道具剖面室 LOD 滞回死区与最小驻留帧防抖状态机。
// 【上游入口与下游输出】直接导入 room.js 纯函数；输出 1,000 帧微震、毛刺抑制与双向切换断言结果。
// 【线程模型与不变量】纯同步确定性仿真，无网络与窗口依赖，使用固定种子伪随机数保证可复现。
// 【安全修改指南】保持 ±0.5% 微震、单帧尖峰与 LOD0<->LOD1<->LOD2 双向切换门禁不降级。

import assert from "node:assert/strict";
import {
  DEFAULT_LOD_CONFIG,
  computeProjectedPixels,
  createLodController,
  lodRenderPolicy,
  scaleFromDistance,
  selectLodPieces,
  targetLodWithHysteresis,
} from "./room.js";

function makePrng(seed) {
  let state = seed >>> 0;
  return () => {
    state = (1664525 * state + 1013904223) >>> 0;
    return state / 0x100000000;
  };
}

function testBoundaryMicroJitter() {
  const { boundaries, hysteresis } = DEFAULT_LOD_CONFIG;
  const rng = makePrng(18201);
  for (let idx = 0; idx < boundaries.length; idx += 1) {
    const boundary = boundaries[idx];
    for (const startLevel of [idx, idx + 1]) {
      const altCtrl = createLodController({}, startLevel);
      for (let frame = 0; frame < 1000; frame += 1) {
        const sign = frame % 2 === 0 ? 1 : -1;
        altCtrl.step(boundary * (1 + sign * 0.005));
      }
      assert.equal(
        altCtrl.snapshot().switchCount,
        0,
        `alternating ±0.5% jitter at boundary ${boundary} (start LOD${startLevel}) should have 0 switches`,
      );

      const randCtrl = createLodController({}, startLevel);
      for (let frame = 0; frame < 1000; frame += 1) {
        const delta = (rng() * 2 - 1) * 0.005;
        randCtrl.step(boundary * (1 + delta));
      }
      assert.equal(
        randCtrl.snapshot().switchCount,
        0,
        `random ±0.5% jitter at boundary ${boundary} (start LOD${startLevel}) should have 0 switches`,
      );
    }

    const edgeCtrl = createLodController({}, idx);
    const lowerEdge = boundary * (1 - hysteresis);
    for (let frame = 0; frame < 1000; frame += 1) {
      const sign = frame % 2 === 0 ? -1 : 1;
      edgeCtrl.step(lowerEdge * (1 + sign * 0.005));
    }
    assert.ok(
      edgeCtrl.snapshot().switchCount <= 1,
      `±0.5% jitter on hysteresis edge ${lowerEdge} must stay <= 1 switch`,
    );
  }
}

function testSingleFrameAndShortSpikesSuppressed() {
  const ctrl = createLodController({}, 0);
  const belowLod1 = 350;
  const stableLod0 = 560;

  for (let cycle = 0; cycle < 20; cycle += 1) {
    const spikeState = ctrl.step(belowLod1);
    assert.equal(spikeState.level, 0, "single-frame spike must not switch LOD");
    assert.equal(spikeState.pendingLevel, 1);
    assert.equal(spikeState.dwellFrames, 1);
    const recoverState = ctrl.step(stableLod0);
    assert.equal(recoverState.level, 0);
    assert.equal(recoverState.pendingLevel, null);
    assert.equal(recoverState.dwellFrames, 0);
  }
  assert.equal(ctrl.snapshot().switchCount, 0);

  for (let frame = 0; frame < 7; frame += 1) {
    const state = ctrl.step(belowLod1);
    assert.equal(state.level, 0, `frame ${frame + 1}/8 must not commit switch`);
    assert.equal(state.dwellFrames, frame + 1);
  }
  ctrl.step(stableLod0);
  assert.equal(ctrl.snapshot().level, 0);
  assert.equal(ctrl.snapshot().switchCount, 0);
}

function testBidirectionalTransitions() {
  const ctrl = createLodController({}, 0);
  const steps = [
    { pixels: 360, expected: 1 },
    { pixels: 240, expected: 2 },
    { pixels: 140, expected: 3 },
    { pixels: 260, expected: 2 },
    { pixels: 400, expected: 1 },
    { pixels: 560, expected: 0 },
  ];
  const visited = [ctrl.snapshot().level];
  for (const { pixels, expected } of steps) {
    for (let frame = 0; frame < 7; frame += 1) {
      const mid = ctrl.step(pixels);
      assert.notEqual(
        mid.level,
        expected,
        `must dwell 8 frames before entering LOD${expected}`,
      );
    }
    const committed = ctrl.step(pixels);
    assert.equal(committed.level, expected);
    assert.equal(committed.switched, true);
    visited.push(committed.level);
  }
  assert.deepEqual(visited, [0, 1, 2, 3, 2, 1, 0]);
  assert.equal(ctrl.snapshot().switchCount, 6);
}

function testGeometryAndProjectionContracts() {
  assert.equal(scaleFromDistance(1), 63);
  assert.equal(scaleFromDistance(2), 31.5);
  assert.equal(targetLodWithHysteresis(Infinity, 2), 0);
  assert.equal(targetLodWithHysteresis(Number.NaN, 1), 1);

  const corners = [];
  for (const x of [-3.5, 3.5]) {
    for (const y of [-2.5, 2.5]) {
      for (const z of [-1, 1]) {
        corners.push([x, y, z]);
      }
    }
  }
  const pieces = [{ positions: corners }];
  const defaultSpan = computeProjectedPixels(pieces, scaleFromDistance(1));
  assert.ok(
    defaultSpan > 480,
    `default scale=63 projected span (${defaultSpan.toFixed(1)}) should start in LOD0`,
  );

  const singleMesh = { pieces };
  assert.equal(selectLodPieces(singleMesh, 2), pieces);
  const multiMesh = { pieces, lods: [pieces, [{ positions: [[0, 0, 0]] }]] };
  assert.equal(selectLodPieces(multiMesh, 1), multiMesh.lods[1]);
  assert.equal(lodRenderPolicy(0).lineWidth, 0.5);
  assert.equal(lodRenderPolicy(0).strokeNonCap, true);
}

testBoundaryMicroJitter();
testSingleFrameAndShortSpikesSuppressed();
testBidirectionalTransitions();
testGeometryAndProjectionContracts();
console.log(
  "PASS test_l182_lod_hysteresis: 1000-frame ±0.5% micro-jitter (0 switches), <8-frame spike suppression, bidirectional LOD0<->LOD1<->LOD2<->LOD3 transitions.",
);
