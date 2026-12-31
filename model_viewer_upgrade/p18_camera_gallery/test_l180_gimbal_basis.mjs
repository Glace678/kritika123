// 【模块职责】在隔离 VM 中回归验证 gallery.js camera() 的全俯仰正交基、极点回退与退化输入守卫。
// 【上游入口与下游输出】读取同目录 gallery.js，输出 1,000 组边界扫描、默认帧等价性与失败帧契约断言结果。
// 【线程模型与不变量】纯单线程离线 Node.js 校验，不修改任何画廊数据或外部文件。
// 【安全修改指南】运行 `node model_viewer_upgrade/p18_camera_gallery/test_l180_gimbal_basis.mjs` 验证全部断言通过。
"use strict";

import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";
import vm from "node:vm";

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const GALLERY_JS_PATH = path.join(__dirname, "gallery.js");

function makeDefaultFrame(yaw, pitch) {
  const x = Math.sin(yaw);
  const z = Math.cos(yaw);
  const flat = Math.cos(pitch);
  const raise = Math.sin(pitch);
  return {
    i: 0,
    status: 1,
    eye: [0.5, 1.4, -3.8],
    forward: [x * flat, raise, z * flat],
    fov: 1.34,
    arm: 4.1,
    flags: 8,
    p: [0.45, 0.5],
    s: [0.55, 0.5],
    whiskers: [1, 2, 3],
    hud: { code: 0, quads: 0, labels: [] },
  };
}

function createDomStub(initialFrame) {
  const gradient = { addColorStop() {} };
  const ctx = {
    createLinearGradient: () => gradient,
    fillRect() {},
    beginPath() {},
    moveTo() {},
    lineTo() {},
    closePath() {},
    fill() {},
    stroke() {},
    setLineDash() {},
    strokeRect() {},
    arc() {},
    fillText() {},
  };
  const elements = {
    stage: { getContext: () => ctx },
    room: { value: "0", addEventListener() {} },
    frame: { value: "0", addEventListener() {} },
    labels: { checked: false, addEventListener() {} },
    status: { dataset: {}, textContent: "" },
  };
  const payload = JSON.stringify([
    {
      id: "open-stage",
      boxes: [[-1, 1, -0.4, -0.1, -1, 1]],
      frames: [initialFrame],
    },
  ]);
  return {
    elements,
    document: {
      querySelector: (selector) => {
        if (selector === "#frames-json") {
          return { textContent: payload };
        }
        return null;
      },
      getElementById: (id) => elements[id],
    },
  };
}

function loadGalleryInVm(initialFrame) {
  const source = fs.readFileSync(GALLERY_JS_PATH, "utf8");
  const stub = createDomStub(initialFrame);
  const context = vm.createContext({
    document: stub.document,
    Math,
    Number,
    Array,
    JSON,
    String,
  });
  vm.runInContext(source, context, { filename: "gallery.js" });
  return {
    camera: context.camera,
    statusEl: stub.elements.status,
  };
}

function dot3(a, b) {
  return a[0] * b[0] + a[1] * b[1] + a[2] * b[2];
}

function cross3(a, b) {
  return [
    a[1] * b[2] - a[2] * b[1],
    a[2] * b[0] - a[0] * b[2],
    a[0] * b[1] - a[1] * b[0],
  ];
}

function extractBasis(cam, eye) {
  const origin = cam(eye);
  const colX = cam([eye[0] + 1, eye[1], eye[2]]).map((v, i) => v - origin[i]);
  const colY = cam([eye[0], eye[1] + 1, eye[2]]).map((v, i) => v - origin[i]);
  const colZ = cam([eye[0], eye[1], eye[2] + 1]).map((v, i) => v - origin[i]);
  return {
    origin,
    right: [colX[0], colY[0], colZ[0]],
    up: [colX[1], colY[1], colZ[1]],
    fwd: [colX[2], colY[2], colZ[2]],
  };
}

function assertValidBasis(cam, frame, label) {
  const safeOrigin = [0, 0, 0];
  if (Array.isArray(frame.eye) && frame.eye.length >= 3) {
    for (let i = 0; i < 3; i++) {
      if (Number.isFinite(frame.eye[i])) {
        safeOrigin[i] = frame.eye[i];
      }
    }
  }
  const { origin, right, up, fwd } = extractBasis(cam, safeOrigin);
  for (const vec of [origin, right, up, fwd]) {
    for (const c of vec) {
      assert.ok(Number.isFinite(c), `${label}: non-finite component ${c}`);
    }
  }
  const lenR = Math.hypot(...right);
  const lenU = Math.hypot(...up);
  const lenF = Math.hypot(...fwd);
  assert.ok(Math.abs(lenR - 1) < 1e-6, `${label}: |right|=${lenR}`);
  assert.ok(Math.abs(lenU - 1) < 1e-6, `${label}: |up|=${lenU}`);
  assert.ok(Math.abs(lenF - 1) < 1e-6, `${label}: |fwd|=${lenF}`);
  assert.ok(Math.abs(dot3(right, up)) < 1e-6, `${label}: right·up != 0`);
  assert.ok(Math.abs(dot3(right, fwd)) < 1e-6, `${label}: right·fwd != 0`);
  assert.ok(Math.abs(dot3(up, fwd)) < 1e-6, `${label}: up·fwd != 0`);
  const det = dot3(cross3(right, up), fwd);
  assert.ok(Math.abs(det - 1) < 1e-4, `${label}: det=${det}`);
}

function scaleForSweepIndex(index) {
  if (index % 17 === 0) {
    return 0.25;
  }
  if (index % 19 === 0) {
    return 1.5;
  }
  return 1.0;
}

function buildPoleAndDegenerateCases() {
  const cases = [];
  const nearOffsetsDeg = [1e-12, 1e-9, 1e-7, 1e-6, 1e-5, 1e-4, 1e-3, 1e-2];
  for (const sign of [-1, 1]) {
    const poleTag = sign > 0 ? "pos" : "neg";
    cases.push({
      label: `exact-pole-${poleTag}90`,
      frame: { eye: [1, 2, 3], forward: [0, sign, 0] },
    });
    for (const offset of nearOffsetsDeg) {
      for (const yaw of [0, 0.7, 2.3]) {
        const pitchRad = ((sign * (90 - offset)) * Math.PI) / 180;
        const flat = Math.cos(pitchRad);
        cases.push({
          label: `near-pole-${sign * (90 - offset)}deg-yaw${yaw}`,
          frame: {
            eye: [0.2, 1.5, -2.0],
            forward: [Math.sin(yaw) * flat, Math.sin(pitchRad), Math.cos(yaw) * flat],
          },
        });
      }
    }
  }
  return cases.concat([
    { label: "zero-forward", frame: { eye: [0, 0, 0], forward: [0, 0, 0] } },
    { label: "tiny-forward", frame: { eye: [0, 0, 0], forward: [1e-12, -1e-12, 1e-12] } },
    { label: "nan-forward", frame: { eye: [1, 2, 3], forward: [NaN, 0, 1] } },
    { label: "inf-forward", frame: { eye: [1, 2, 3], forward: [Infinity, 1, 0] } },
    { label: "neg-inf-forward", frame: { eye: [1, 2, 3], forward: [0, -Infinity, 1] } },
    { label: "overflow-hypot-forward", frame: { eye: [1, 2, 3], forward: [1e308, 1e308, 1e308] } },
    { label: "missing-forward", frame: { eye: [1, 2, 3], forward: null } },
    { label: "nan-eye", frame: { eye: [NaN, 1.5, -Infinity], forward: [0, 0, 1] } },
    { label: "missing-eye", frame: { eye: undefined, forward: [0, -1, 0] } },
    { label: "non-unit-0.25x", frame: { eye: [0, 1, -2], forward: [0, 0, 0.25] } },
    { label: "non-unit-1.5x", frame: { eye: [0, 1, -2], forward: [0.9, -0.3, 1.2] } },
    { label: "non-unit-1e-5x", frame: { eye: [0, 1, -2], forward: [0, 1e-5, 1e-5] } },
    { label: "non-unit-1e5x", frame: { eye: [0, 1, -2], forward: [-1e5, 2e4, 5e4] } },
  ]);
}

function buildSweepCases() {
  const cases = buildPoleAndDegenerateCases();
  const remaining = 1000 - cases.length;
  for (let i = 0; i < remaining; i++) {
    const pitchDeg = -90 + (180 * i) / (remaining - 1);
    const pitchRad = (pitchDeg * Math.PI) / 180;
    const yawRad = (i * 2.399963229728653) % (2 * Math.PI);
    const scale = scaleForSweepIndex(i);
    const flat = Math.cos(pitchRad);
    cases.push({
      label: `sweep-${i}-pitch${pitchDeg.toFixed(4)}deg-scale${scale}`,
      frame: {
        eye: [Math.sin(yawRad), 1.25, Math.cos(yawRad)],
        forward: [
          Math.sin(yawRad) * flat * scale,
          Math.sin(pitchRad) * scale,
          Math.cos(yawRad) * flat * scale,
        ],
      },
    });
  }
  return cases;
}

function legacyCamera(f) {
  const raw = cross3([0, 1, 0], f.forward);
  const d = Math.hypot(...raw);
  const right = raw.map((x) => x / d);
  const up = cross3(f.forward, right);
  return (world) => {
    const v = world.map((x, i) => x - f.eye[i]);
    return [dot3(v, right), dot3(v, up), dot3(v, f.forward)];
  };
}

function main() {
  const defaultFrame = makeDefaultFrame(0.6, -0.14);
  const { camera } = loadGalleryInVm(defaultFrame);

  // 1. 1,000-case boundary sweep across [-90°, +90°], near-pole, non-unit, and degenerate inputs.
  const cases = buildSweepCases();
  assert.equal(cases.length, 1000, "sweep must run exactly 1,000 cases");
  for (const item of cases) {
    const cam = camera(item.frame);
    assertValidBasis(cam, item.frame, item.label);
    const probe = cam([3.2, -1.7, 5.4]);
    for (const coord of probe) {
      assert.ok(Number.isFinite(coord), `${item.label}: probe output non-finite`);
    }
  }

  // 2. Equivalence against legacy camera() on default -0.14 rad pitch frames (< 1e-12 error).
  const probePoints = [
    [0, 0, 0],
    [-8, -0.4, -8],
    [8, 4.2, 7.5],
    [1.234, 2.345, -3.456],
  ];
  let maxErr = 0;
  for (let i = 0; i < 36; i++) {
    const yaw = (2 * Math.PI * i) / 36;
    const frame = makeDefaultFrame(yaw, -0.14);
    const oldCam = legacyCamera(frame);
    const newCam = camera(frame);
    for (const pt of probePoints) {
      const a = oldCam(pt);
      const b = newCam(pt);
      for (let k = 0; k < 3; k++) {
        maxErr = Math.max(maxErr, Math.abs(a[k] - b[k]));
      }
    }
  }
  assert.ok(maxErr < 1e-12, `default -0.14 rad regression maxErr=${maxErr} >= 1e-12`);

  // 3. Failed-frame contract (f.status !== 1 keeps empty canvas & message).
  const failed = loadGalleryInVm({ i: 0, status: 0 });
  assert.equal(
    failed.statusEl.textContent,
    "此帧没有通过原生镜位检查，保留空画面。",
    "failed frame contract must remain unchanged",
  );

  console.log(
    `PASS: 1000/1000 gimbal basis sweep passed (0 failures); default -0.14 rad maxErr=${maxErr.toExponential(2)}; failed-frame contract OK.`,
  );
}

main();
