// 【模块职责】验证 gallery.js 的 projection/near/clipZ/solid/drawWall 视锥与投影边界守卫。
// 【上游入口与下游输出】通过 node:vm 加载同目录 gallery.js，执行 1,000 组边界扫描与原生精度回归。
// 【线程模型与不变量】单线程确定性执行，所有用例可重复复现，不依赖网络或外部浏览器。
// 【安全修改指南】运行 `node model_viewer_upgrade/p18_camera_gallery/test_l180_frustum_projection.mjs` 验证 100% 通过。
import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";
import vm from "node:vm";

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const GALLERY_JS_PATH = path.join(__dirname, "gallery.js");

function createGalleryHarness() {
  const recordedPoints = [];
  const ctx = {
    createLinearGradient: () => ({ addColorStop: () => {} }),
    fillRect: () => {},
    strokeRect: () => {},
    setLineDash: () => {},
    beginPath: () => {},
    moveTo: (x, y) => recordedPoints.push([x, y]),
    lineTo: (x, y) => recordedPoints.push([x, y]),
    closePath: () => {},
    fill: () => {},
    stroke: () => {},
    arc: () => {},
    fillText: () => {},
  };
  const elements = {
    stage: { getContext: () => ctx },
    room: { value: "0", addEventListener: () => {} },
    frame: { value: "0", addEventListener: () => {} },
    labels: { checked: false, addEventListener: () => {} },
    status: { dataset: {}, textContent: "" },
  };
  const bootstrapData = JSON.stringify([
    { id: 0, boxes: [], frames: [{ i: 0, status: -1 }] },
  ]);
  const sandbox = {
    document: {
      querySelector: (sel) => {
        if (sel === "#frames-json") {
          return { textContent: bootstrapData };
        }
        return null;
      },
      getElementById: (id) => elements[id] || null,
    },
    Math,
    Number,
    Array,
    JSON,
  };
  const context = vm.createContext(sandbox);
  const code = fs.readFileSync(GALLERY_JS_PATH, "utf8");
  vm.runInContext(code, context, { filename: "gallery.js" });
  const constants = vm.runInContext(
    "({ W, H, NEAR_Z, FAR_Z, FOV_MIN, FOV_MAX, CLIP_EPS, CANVAS_LIMIT })",
    context,
  );
  return {
    constants,
    recordedPoints,
    projection: context.projection,
    near: context.near,
    clipZ: context.clipZ,
    solid: context.solid,
    drawWall: context.drawWall,
    camera: context.camera,
  };
}

function isSafePoint2(pt, limit) {
  return (
    Array.isArray(pt) &&
    pt.length === 2 &&
    Number.isFinite(pt[0]) &&
    Number.isFinite(pt[1]) &&
    Math.abs(pt[0]) <= limit &&
    Math.abs(pt[1]) <= limit
  );
}

function runFovSweep(h) {
  const { W, H, FOV_MIN, FOV_MAX, CANVAS_LIMIT } = h.constants;
  const specialFovs = [
    0, -0, -1e-9, -0.35, -1.34, -Math.PI, -10,
    Math.PI, Math.PI + 1e-6, 4.0, 2 * Math.PI, 100,
    Number.NaN, Number.POSITIVE_INFINITY, Number.NEGATIVE_INFINITY,
    undefined, null, "1.34",
    1e-12, 1e-9, 1e-4, 0.1, 0.3499, FOV_MIN, 0.8, 1.34, 2.0, FOV_MAX,
    2.5001, 2.8, Math.PI - 1e-6,
  ];
  let passed = 0;
  for (let i = 0; i < 200; i++) {
    const fov = i < specialFovs.length ? specialFovs[i] : -1.5 + (i - specialFovs.length) * 0.04;
    const v = [1.2, -0.8, 4.0];
    const out = h.projection(v, { fov });
    const illegal = typeof fov !== "number" || !Number.isFinite(fov) || fov <= 0 || fov >= Math.PI;
    if (illegal) {
      assert.equal(out, null, `illegal fov=${String(fov)} must return null`);
    } else {
      assert.ok(isSafePoint2(out, CANVAS_LIMIT), `valid/clamped fov=${fov} must produce safe finite point`);
      assert.ok(out[0] > W * 0.5, `fov=${fov} with +x must not flip horizontally`);
      assert.ok(out[1] > H * 0.5, `fov=${fov} with -y must not flip vertically`);
      if (fov >= FOV_MIN && fov <= FOV_MAX) {
        const k = W / (2 * Math.tan(fov * 0.5));
        assert.ok(Math.abs(out[0] - (W * 0.5 + (k * v[0]) / v[2])) < 1e-9);
        assert.ok(Math.abs(out[1] - (H * 0.5 - (k * v[1]) / v[2])) < 1e-9);
      }
    }
    passed++;
  }
  return passed;
}

function checkDepthProjection(h, idx) {
  const { W, H, NEAR_Z, FAR_Z, CANVAS_LIMIT } = h.constants;
  const specialZ = [
    0, -0, -1e-9, -0.04, -1.0, -500,
    NEAR_Z - 1e-9, NEAR_Z, NEAR_Z + 1e-9,
    FAR_Z - 1e-9, FAR_Z, FAR_Z + 1e-9, 5000, 1e9,
    Number.NaN, Number.POSITIVE_INFINITY, Number.NEGATIVE_INFINITY,
  ];
  const z = idx < specialZ.length ? specialZ[idx] : -50 + idx * 7.5;
  const v = [0.75, 0.5, z];
  const out = h.projection(v, { fov: 1.34 });
  if (!Number.isFinite(z) || z < NEAR_Z || z > FAR_Z) {
    assert.equal(out, null, `out-of-frustum z=${String(z)} must return null`);
  } else {
    assert.ok(isSafePoint2(out, CANVAS_LIMIT), `in-frustum z=${z} must project finitely`);
    assert.ok(out[0] > W * 0.5 && out[1] < H * 0.5, `z=${z} must preserve orientation`);
  }
}

function checkClipPolygon(h, idx) {
  const { NEAR_Z, FAR_Z } = h.constants;
  const mode = idx % 5;
  let poly;
  if (mode === 0) {
    poly = [[Number.NaN, 0, Number.NaN], [1, 0, 2], [1, 1, 2], [0, 1, 2]];
  } else if (mode === 1) {
    const eps = 1e-13 * ((idx % 7) + 1);
    poly = [[-1, -1, NEAR_Z - eps], [1, -1, NEAR_Z + eps], [1, 1, NEAR_Z + eps], [-1, 1, NEAR_Z - eps]];
  } else if (mode === 2) {
    poly = [[-2, -2, -1], [2, -2, FAR_Z + 200], [2, 2, FAR_Z + 200], [-2, 2, -1]];
  } else if (mode === 3) {
    poly = [[-1, -1, FAR_Z + 1 + idx], [1, -1, FAR_Z + 5 + idx], [1, 1, FAR_Z + 5 + idx], [-1, 1, FAR_Z + 1 + idx]];
  } else {
    poly = [[-1, -1, NEAR_Z], [1, -1, FAR_Z], [1, 1, FAR_Z], [-1, 1, NEAR_Z]];
  }
  const clipped = h.near(poly);
  if (mode === 0 || mode === 3) {
    assert.equal(clipped.length, 0, `invalid/far polygon mode=${mode} must be discarded`);
  }
  for (const pt of clipped) {
    assert.ok(
      Number.isFinite(pt[0]) && Number.isFinite(pt[1]) && Number.isFinite(pt[2]),
      "clipped vertex must be finite",
    );
    assert.ok(pt[2] >= NEAR_Z && pt[2] <= FAR_Z, `clipped z=${pt[2]} must lie in [NEAR_Z, FAR_Z]`);
  }
}

function runDepthAndClipSweep(h) {
  let passed = 0;
  for (let i = 0; i < 200; i++) {
    checkDepthProjection(h, i);
    passed++;
  }
  for (let i = 0; i < 200; i++) {
    checkClipPolygon(h, i);
    passed++;
  }
  return passed;
}

function buildSweepBox(idx) {
  const kind = idx % 8;
  if (kind === 0) {
    return [-1, 1, -1, 1, 1200 + idx, 1210 + idx];
  }
  if (kind === 1) {
    return [-2, 2, -2, 2, -2, 2];
  }
  if (kind === 2) {
    return [Number.NaN, 1, -1, 1, 2, 4];
  }
  if (kind === 3) {
    return [2, -2, -1, 1, 2, 4];
  }
  if (kind === 4) {
    return [0, 0, -1, 1, 2, 4];
  }
  if (kind === 5) {
    return [-1, 1, -1, 1, -5, -1];
  }
  if (kind === 6) {
    return [-2, 2, -2, 2, 995, 1015];
  }
  return [-1, 1, -1, 1, 1 + (idx % 20) * 0.5, 2 + (idx % 20) * 0.5];
}

function runSolidSweep(h) {
  const { CANVAS_LIMIT } = h.constants;
  const frame = { eye: [0, 0, 0], forward: [0, 0, 1], fov: 1.34 };
  const cam = h.camera(frame);
  let passed = 0;
  for (let i = 0; i < 400; i++) {
    const box = buildSweepBox(i);
    const walls = h.solid(box, cam, frame, i);
    const kind = i % 8;
    if (kind === 0 || kind === 2 || kind === 3 || kind === 4 || kind === 5) {
      assert.equal(walls.length, 0, `box kind=${kind} must produce zero drawable walls`);
    }
    for (const wall of walls) {
      assert.ok(wall.points.length >= 3, "wall must have at least 3 points");
      assert.ok(Number.isFinite(wall.depth), "wall depth must be finite");
      for (const pt of wall.points) {
        assert.ok(isSafePoint2(pt, CANVAS_LIMIT), "wall point must be finite and bounded");
      }
      h.drawWall(wall);
    }
    passed++;
  }
  h.drawWall({ points: [[Number.NaN, 0], [1, 1], [2, 2]], shade: 30 });
  h.drawWall({ points: [[0, 0], [1, 1]], shade: 30 });
  for (const [x, y] of h.recordedPoints) {
    assert.ok(Number.isFinite(x) && Number.isFinite(y), "Canvas must never receive non-finite coords");
  }
  return passed;
}

function verifyNativeGalleryParity(h) {
  const { W, H } = h.constants;
  const frame = { eye: [0, 1.5, -4.1], forward: [0, -0.14, 0.990151503558925], fov: 1.34 };
  const cam = h.camera(frame);
  const roomBoxes = [
    [-8, 8, -0.4, -0.1, -8, 8],
    [-8, 8, -0.1, 4.2, 7.3, 7.5],
    [-5, 5, -0.1, 3.0, -2.9, -2.7],
    [-2.3, -1.9, -0.1, 3.1, -2.0, 1.2],
    [2.0, 2.35, -0.1, 3.2, -0.8, -0.4],
  ];
  const kRef = W / (2 * Math.tan(frame.fov * 0.5));
  let maxErr = 0;
  let checkedVertices = 0;
  for (let b = 0; b < roomBoxes.length; b++) {
    const box = roomBoxes[b];
    const walls = h.solid(box, cam, frame, b);
    assert.ok(walls.length > 0, `normal room box ${b} must render visible walls`);
    for (let i = 0; i < 8; i++) {
      const world = [0, 1, 2].map((axis) => box[2 * axis + ((i >> axis) & 1)]);
      const v = cam(world);
      if (v[2] >= 0.04 && v[2] <= 1000) {
        const got = h.projection(v, frame);
        const expX = W * 0.5 + (kRef * v[0]) / v[2];
        const expY = H * 0.5 - (kRef * v[1]) / v[2];
        maxErr = Math.max(maxErr, Math.abs(got[0] - expX), Math.abs(got[1] - expY));
        checkedVertices++;
      }
    }
  }
  assert.ok(checkedVertices > 0, "must verify at least one normal room vertex");
  assert.ok(maxErr < 1e-9, `native gallery projection error ${maxErr} exceeded 1e-9`);
  return { maxErr, checkedVertices };
}

function main() {
  const h = createGalleryHarness();
  const fovPassed = runFovSweep(h);
  const depthPassed = runDepthAndClipSweep(h);
  const solidPassed = runSolidSweep(h);
  const total = fovPassed + depthPassed + solidPassed;
  assert.equal(total, 1000, "sweep must execute exactly 1,000 cases");
  const parity = verifyNativeGalleryParity(h);
  console.log(
    JSON.stringify({
      sweep_total: total,
      sweep_passed: total,
      pass_rate_pct: 100.0,
      fov_cases: fovPassed,
      depth_and_clip_cases: depthPassed,
      solid_cases: solidPassed,
      native_parity_vertices: parity.checkedVertices,
      native_parity_max_error: parity.maxErr,
    }),
  );
}

main();
