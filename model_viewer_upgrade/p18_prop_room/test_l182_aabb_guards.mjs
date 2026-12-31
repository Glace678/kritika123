// 【模块职责】验证 model_viewer_upgrade/p18_prop_room/room.js 的 AABB 清洗、退化回退与异常熔断提示。
// 【上下游】直接导入 room.js 并在隔离的模拟 Canvas2D 与 fetch 环境下执行对抗用例与正常展板回归。
// 【线程模型与不变量】纯内存断言，无外部网络或磁盘副作用；所有用例必须保证 Canvas2D 零非有限与零超界坐标。
// 【验证】运行 node model_viewer_upgrade/p18_prop_room/test_l182_aabb_guards.mjs，返回退出码 0。

import assert from "node:assert/strict";
import {
  DEFAULT_SCALE,
  GeometryGuardError,
  MAX_COORD_EXTENT,
  computeSafeBounds,
  initRoom,
  project,
  sanitizeMeshPayload,
} from "./room.js";

const GENERIC_DISABLED_TEXT = "此剖面不可用或未启用；未显示旧结果。";
const COSMIC_CANVAS_LIMIT = 1e5;

function createMockEnv(fetchHandler) {
  const stats = {
    moveToCount: 0,
    lineToCount: 0,
    clearRectCount: 0,
    nonFiniteCoords: 0,
    cosmicCoords: 0,
    coords: [],
  };

  function recordPoint(x, y) {
    stats.coords.push([x, y]);
    if (!Number.isFinite(x) || !Number.isFinite(y)) {
      stats.nonFiniteCoords++;
      return;
    }
    if (Math.abs(x) > COSMIC_CANVAS_LIMIT || Math.abs(y) > COSMIC_CANVAS_LIMIT) {
      stats.cosmicCoords++;
    }
  }

  const ctx = {
    fillStyle: "",
    strokeStyle: "",
    font: "",
    lineWidth: 1,
    fillRect() {},
    fillText() {},
    clearRect() {
      stats.clearRectCount++;
    },
    beginPath() {},
    closePath() {},
    fill() {},
    stroke() {},
    moveTo(x, y) {
      stats.moveToCount++;
      recordPoint(x, y);
    },
    lineTo(x, y) {
      stats.lineToCount++;
      recordPoint(x, y);
    },
  };

  const elements = {
    view: {
      width: 880,
      height: 438,
      getContext() {
        return ctx;
      },
      setPointerCapture() {},
    },
    angle: { value: "15" },
    depth: { value: "1" },
    cool: { value: "0.5" },
    "angle-read": { value: "" },
    "cool-read": { value: "" },
    status: { textContent: "" },
  };

  const doc = {
    getElementById(id) {
      return elements[id];
    },
  };

  const controller = initRoom(doc, fetchHandler);
  return { controller, elements, stats };
}

function makeNormalTilePayload() {
  return {
    source: "authored perforated display tile",
    unit: "display unit",
    pieces: [
      {
        positions: [
          [-3.5, -2.5, -1.0],
          [3.5, -2.5, -1.0],
          [3.5, 2.5, 1.0],
          [-3.5, 2.5, 1.0],
        ],
        triangles: [
          [0, 1, 2],
          [0, 2, 3],
        ],
        cap_begin: 2,
        cap_corner_uv: [],
        old_caps: [],
        volume: 62.0,
      },
    ],
    steps: [{ native_ns: 250000, loops: 3, holes: 2 }],
  };
}

function jsonResponse(payload, status = 200, statusText = "OK") {
  return Promise.resolve({
    ok: status >= 200 && status < 300,
    status,
    statusText,
    async json() {
      return payload;
    },
  });
}

async function runTests() {
  // 1. 正常双孔展板回归：中心精确 [0,0,0]、缩放精确 63、投影与原公式一致
  {
    const normal = makeNormalTilePayload();
    const sanitized = sanitizeMeshPayload(normal);
    assert.deepEqual(sanitized.bounds.center, [0, 0, 0]);
    assert.equal(sanitized.bounds.scale, DEFAULT_SCALE);
    assert.equal(sanitized.bounds.isDegenerate, false);

    const p = [1.5, -1.0, 0.5];
    const n = 0.725;
    const projected = project(p, n, sanitized.bounds);
    const legacy = [
      440 + (p[0] * 0.92 - p[1] * 0.46) * 63,
      218 - ((p[2] + n) * 0.86 + p[1] * 0.69 + p[0] * 0.29) * 63,
      p[0] * 0.4 + p[1] * 0.77 + (p[2] + n) * 0.46,
    ];
    assert.deepEqual(projected, legacy);

    const env = createMockEnv(() => jsonResponse(normal));
    await env.controller.load();
    assert.equal(env.stats.nonFiniteCoords, 0);
    assert.equal(env.stats.cosmicCoords, 0);
    assert.ok(env.stats.moveToCount > 0);
    assert.ok(env.elements.status.textContent.includes("总体积 62.0000"));
  }

  // 2. 退化零体积网格：不得除以零产生 Infinity，回退至有界最小包围半径
  {
    const zeroVol = {
      pieces: [
        {
          positions: [
            [2, 3, 4],
            [2, 3, 4],
            [2, 3, 4],
          ],
          triangles: [[0, 1, 2]],
          volume: 0,
        },
      ],
      steps: [],
    };
    const bounds = computeSafeBounds(zeroVol.pieces);
    assert.equal(bounds.isDegenerate, true);
    assert.equal(Number.isFinite(bounds.scale), true);
    assert.ok(bounds.scale > 0);

    const env = createMockEnv(() => jsonResponse(zeroVol));
    await env.controller.load();
    assert.equal(env.stats.nonFiniteCoords, 0);
    assert.equal(env.stats.cosmicCoords, 0);
    assert.ok(env.elements.status.textContent.includes("退化零体积"));
    assert.notEqual(env.elements.status.textContent, GENERIC_DISABLED_TEXT);
  }

  // 3. 六组前端异常网格熔断对抗用例：空网格、NaN、Infinity、倒置极值、1e12 超界、越界三角索引
  const adversarialCases = [
    {
      name: "empty_mesh",
      code: "EMPTY_MESH",
      payload: { pieces: [], steps: [] },
    },
    {
      name: "nan_vertex",
      code: "NON_FINITE_COORDS",
      payload: {
        pieces: [
          {
            positions: [
              [Number.NaN, 0, 0],
              [1, 0, 0],
              [0, 1, 0],
            ],
            triangles: [[0, 1, 2]],
          },
        ],
      },
    },
    {
      name: "infinity_vertex",
      code: "NON_FINITE_COORDS",
      payload: {
        pieces: [
          {
            positions: [
              [0, Number.POSITIVE_INFINITY, 0],
              [1, 0, 0],
              [0, 1, 0],
            ],
            triangles: [[0, 1, 2]],
          },
        ],
      },
    },
    {
      name: "inverted_aabb",
      code: "INVERTED_BOUNDS",
      payload: {
        pieces: [
          {
            aabb: { min: [10, 10, 10], max: [-10, -10, -10] },
            positions: [
              [0, 0, 0],
              [1, 0, 0],
              [0, 1, 0],
            ],
            triangles: [[0, 1, 2]],
          },
        ],
      },
    },
    {
      name: "cosmic_1e12_coord",
      code: "COSMIC_COORDS",
      payload: {
        pieces: [
          {
            positions: [
              [1e12, 0, 0],
              [1, 0, 0],
              [0, 1, 0],
            ],
            triangles: [[0, 1, 2]],
          },
        ],
      },
    },
    {
      name: "out_of_range_triangle_index",
      code: "OUT_OF_RANGE_INDEX",
      payload: {
        pieces: [
          {
            positions: [
              [0, 0, 0],
              [1, 0, 0],
              [0, 1, 0],
            ],
            triangles: [[0, 1, 999]],
          },
        ],
      },
    },
  ];

  for (const tc of adversarialCases) {
    assert.throws(
      () => sanitizeMeshPayload(tc.payload),
      (err) => err instanceof GeometryGuardError && err.code === tc.code,
      `${tc.name} should throw GeometryGuardError(${tc.code})`,
    );

    const env = createMockEnv(() => jsonResponse(tc.payload));
    await env.controller.load();
    assert.equal(env.stats.nonFiniteCoords, 0, `${tc.name} nonFiniteCoords must be 0`);
    assert.equal(env.stats.cosmicCoords, 0, `${tc.name} cosmicCoords must be 0`);
    assert.equal(env.stats.moveToCount, 0, `${tc.name} must block Canvas2D drawing`);
    assert.ok(env.stats.clearRectCount >= 1, `${tc.name} must clear canvas`);
    assert.ok(
      env.elements.status.textContent.includes("几何熔断"),
      `${tc.name} status should report geometry circuit-breaker, got: ${env.elements.status.textContent}`,
    );
    assert.notEqual(
      env.elements.status.textContent,
      GENERIC_DISABLED_TEXT,
      `${tc.name} must not fall back to generic disabled text`,
    );
  }

  // 4. 边界合法大尺度网格（<= MAX_COORD_EXTENT）自动缩放适配视口，不产生超界画布坐标
  {
    const largeValid = {
      pieces: [
        {
          positions: [
            [-MAX_COORD_EXTENT, -MAX_COORD_EXTENT, -10],
            [MAX_COORD_EXTENT, -MAX_COORD_EXTENT, -10],
            [0, MAX_COORD_EXTENT, 10],
          ],
          triangles: [[0, 1, 2]],
        },
      ],
    };
    const env = createMockEnv(() => jsonResponse(largeValid));
    await env.controller.load();
    assert.equal(env.stats.nonFiniteCoords, 0);
    assert.equal(env.stats.cosmicCoords, 0);
    assert.ok(env.stats.moveToCount > 0);
  }

  // 5. 区分 HTTP 404、HTTP 422 与网络异常的 #status 提示
  {
    const env404 = createMockEnv(() => jsonResponse({}, 404, "Not Found"));
    await env404.controller.load();
    assert.ok(env404.elements.status.textContent.includes("HTTP 404"));

    const env422 = createMockEnv(() => jsonResponse({}, 422, "piece 0 position 0 exceeds MAX_COORD_EXTENT"));
    await env422.controller.load();
    assert.ok(env422.elements.status.textContent.includes("几何熔断"));
    assert.ok(env422.elements.status.textContent.includes("HTTP 422"));

    const envNet = createMockEnv(() => Promise.reject(new TypeError("Failed to fetch")));
    await envNet.controller.load();
    assert.ok(envNet.elements.status.textContent.includes("网络或路由不可用"));
  }

  console.log("ALL L182 AABB & MESH GUARD TESTS PASSED");
}

await runTests();
