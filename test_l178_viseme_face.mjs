// 【模块职责】验证 face.js 的 12 槽音素白名单映射、权重 [0, 1] 钳制与 500 组 Fuzz 零崩溃不变量。
// 【上下游】导入 model_viewer_upgrade/p18_viseme_room/face.js；仅使用合成 Canvas 2D 记录器输出断言结果。
// 【不变量】单线程确定性种子，无外部网络或原生图形依赖，不修改任何仓内资产文件。
// 【修改指南】运行 `node --test test_l178_viseme_face.mjs` 核验；新增槽位必须与 p18_viseme_codec.py 同步。
import test from "node:test";
import assert from "node:assert/strict";
import {
  VISEME_SHAPES,
  resolveVisemeIndex,
  clampUnitWeight,
  draw
} from "./model_viewer_upgrade/p18_viseme_room/face.js";

const EXPECTED_SHAPES = [
  "REST", "MBP", "FV", "TH", "TDN", "SZ", "SHCH", "A", "E", "I", "O", "U"
];

const REFERENCE_POSES = [
  [48, 2, 0, 0],
  [50, 1, 0, 0],
  [53, 7, 0.85, 0],
  [45, 13, 0.42, 0.8],
  [43, 16, 0.3, 0.64],
  [54, 8, 0.74, 0.12],
  [39, 11, 0.62, 0.05],
  [52, 37, 0.14, 0.42],
  [57, 20, 0.38, 0.21],
  [66, 10, 0.53, 0.1],
  [35, 31, 0.08, 0.18],
  [23, 23, 0, 0.08]
];

function createRecordingCanvas() {
  const ops = [];
  let fillStyle = "";
  const ctx = {
    set fillStyle(val) {
      fillStyle = val;
    },
    get fillStyle() {
      return fillStyle;
    },
    fillRect(x, y, w, h) {
      ops.push({ op: "fillRect", x, y, w, h, color: fillStyle });
    },
    beginPath() {},
    ellipse(x, y, rx, ry, rot, start, end) {
      if (rx < 0 || ry < 0) {
        throw new RangeError(`negative ellipse radius: rx=${rx}, ry=${ry}`);
      }
      ops.push({ op: "ellipse", x, y, rx, ry, rot, start, end, color: fillStyle });
    },
    fill() {}
  };
  return {
    ops,
    canvas: {
      getContext(kind) {
        return kind === "2d" ? ctx : null;
      }
    }
  };
}

function drawReference(a, b, t) {
  const { ops, canvas } = createRecordingCanvas();
  const ctx = canvas.getContext("2d");
  const v = REFERENCE_POSES[a].map((p, k) => p + (REFERENCE_POSES[b][k] - p) * t);
  const put = (x, y, w, h, color) => {
    ctx.fillStyle = color;
    ctx.beginPath();
    ctx.ellipse(x, y, w, h, 0, 0, Math.PI * 2);
    ctx.fill();
  };
  ctx.fillStyle = "#263141";
  ctx.fillRect(0, 0, 520, 268);
  put(260, 114, 111, 111, "#d4a68f");
  put(219, 91, 14, 4, "#473d49");
  put(301, 91, 14, 4, "#473d49");
  const [w, h, teeth, tongue] = v;
  put(260, 157, w + 4, h + 4, "#995f6b");
  put(260, 157, w, Math.max(h, 1), "#492f45");
  if (teeth > 0.05 && h > 4) {
    put(260, 155 - h * 0.42, w * 0.83, Math.max(1, h * teeth * 0.35), "#f3e5cf");
  }
  if (tongue > 0.05 && h > 5) {
    put(260, 157 + h * 0.4, w * 0.55, Math.max(1, h * tongue * 0.35), "#d98b93");
  }
  return ops;
}

function createMulberry32(seed) {
  let state = seed >>> 0;
  return () => {
    state = (state + 0x6d2b79f5) >>> 0;
    let z = Math.imul(state ^ (state >>> 15), 1 | state);
    z = (z + Math.imul(z ^ (z >>> 7), 61 | z)) ^ z;
    return ((z ^ (z >>> 14)) >>> 0) / 4294967296;
  };
}

test("VISEME_SHAPES matches 12-slot authoritative whitelist and is frozen", () => {
  assert.deepEqual([...VISEME_SHAPES], EXPECTED_SHAPES);
  assert.equal(VISEME_SHAPES.length, 12);
  assert.equal(Object.isFrozen(VISEME_SHAPES), true);
});

test("resolveVisemeIndex maps valid slots and rejects invalid inputs to 0", () => {
  for (let i = 0; i < EXPECTED_SHAPES.length; i += 1) {
    assert.equal(resolveVisemeIndex(i), i);
    assert.equal(resolveVisemeIndex(EXPECTED_SHAPES[i]), i);
    assert.equal(resolveVisemeIndex(`  ${EXPECTED_SHAPES[i].toLowerCase()} \t `), i);
  }
  assert.equal(Object.is(resolveVisemeIndex(-0), 0), true);

  const invalidValues = [
    -1, 12, 999, 1.5, -0.1, Number.NaN, Number.POSITIVE_INFINITY, Number.NEGATIVE_INFINITY,
    "", "   ", "0", "1", "UNKNOWN", "toString", "constructor", "__proto__", "valueOf",
    null, undefined, true, false, {}, [], [1], { valueOf: () => 2 }, Symbol("A"), 1n
  ];
  for (const bad of invalidValues) {
    assert.equal(resolveVisemeIndex(bad), 0, `expected 0 for ${String(bad)}`);
  }
});

test("clampUnitWeight clamps finite numbers to [0, 1] and falls back non-finite/non-number to 0", () => {
  assert.equal(Object.is(clampUnitWeight(0), 0), true);
  assert.equal(Object.is(clampUnitWeight(-0), 0), true);
  assert.equal(clampUnitWeight(0.25), 0.25);
  assert.equal(clampUnitWeight(0.75), 0.75);
  assert.equal(clampUnitWeight(1), 1);
  assert.equal(clampUnitWeight(-1e-9), 0);
  assert.equal(clampUnitWeight(-100), 0);
  assert.equal(clampUnitWeight(1 + 1e-9), 1);
  assert.equal(clampUnitWeight(42), 1);

  const fallbackValues = [
    Number.NaN, Number.POSITIVE_INFINITY, Number.NEGATIVE_INFINITY,
    null, undefined, true, false, "0.5", "1", {}, [], Symbol("t"), 1n
  ];
  for (const bad of fallbackValues) {
    assert.equal(clampUnitWeight(bad), 0, `expected 0 for ${String(bad)}`);
  }
});

test("draw preserves exact output equivalence for valid 12-slot inputs and handles null canvas", () => {
  assert.doesNotThrow(() => draw(null, 0, 1, 0.5));
  assert.doesNotThrow(() => draw(undefined, 0, 1, 0.5));
  assert.doesNotThrow(() => draw({}, 0, 1, 0.5));
  assert.doesNotThrow(() => draw({ getContext: () => null }, 0, 1, 0.5));

  const weights = [0, 0.25, 0.5, 0.75, 1];
  for (let a = 0; a < 12; a += 1) {
    for (let b = 0; b < 12; b += 1) {
      for (const t of weights) {
        const rec = createRecordingCanvas();
        draw(rec.canvas, a, b, t);
        assert.deepEqual(rec.ops, drawReference(a, b, t));
      }
    }
  }

  const byName = createRecordingCanvas();
  draw(byName.canvas, "  shch ", "o", 0.4);
  assert.deepEqual(byName.ops, drawReference(6, 10, 0.4));
});

function assertBoundedEllipses(rec, caseIndex) {
  const ellipses = rec.ops.filter((op) => op.op === "ellipse");
  assert.ok(ellipses.length >= 5 && ellipses.length <= 7, `case #${caseIndex} ellipse count`);
  for (const e of ellipses) {
    assert.equal(Number.isFinite(e.x), true, `case #${caseIndex} non-finite x`);
    assert.equal(Number.isFinite(e.y), true, `case #${caseIndex} non-finite y`);
    assert.equal(Number.isFinite(e.rx), true, `case #${caseIndex} non-finite rx`);
    assert.equal(Number.isFinite(e.ry), true, `case #${caseIndex} non-finite ry`);
    assert.ok(e.rx >= 0 && e.rx <= 111, `case #${caseIndex} out-of-bound rx=${e.rx}`);
    assert.ok(e.ry >= 0 && e.ry <= 111, `case #${caseIndex} out-of-bound ry=${e.ry}`);
  }
  const outerMouth = ellipses[3];
  const innerMouth = ellipses[4];
  assert.ok(outerMouth.rx >= 27 && outerMouth.rx <= 70, `case #${caseIndex} outer rx=${outerMouth.rx}`);
  assert.ok(outerMouth.ry >= 5 && outerMouth.ry <= 41, `case #${caseIndex} outer ry=${outerMouth.ry}`);
  assert.ok(innerMouth.rx >= 23 && innerMouth.rx <= 66, `case #${caseIndex} inner rx=${innerMouth.rx}`);
  assert.ok(innerMouth.ry >= 1 && innerMouth.ry <= 37, `case #${caseIndex} inner ry=${innerMouth.ry}`);
}

test("draw survives 500 seeded fuzz cases with zero crashes and bounded finite radii", () => {
  const rand = createMulberry32(1782026);
  const badIds = [
    -1, -99, 12, 13, 1000, 1.5, 3.14, Number.NaN, Number.POSITIVE_INFINITY, Number.NEGATIVE_INFINITY,
    "UNKNOWN", "", "   ", "toString", "constructor", "__proto__", "3",
    null, undefined, true, false, {}, [], { a: 1 }
  ];
  const badWeights = [
    Number.NaN, Number.POSITIVE_INFINITY, Number.NEGATIVE_INFINITY,
    -0.01, -1, -50, -1e6, 1.01, 2, 100, 1e6,
    null, undefined, true, false, "0.5", {}
  ];

  const pick = (arr) => arr[Math.floor(rand() * arr.length)];
  const pickViseme = () => {
    const r = rand();
    if (r < 0.55) {
      return pick(badIds);
    }
    if (r < 0.8) {
      return Math.floor(rand() * 12);
    }
    return ` ${EXPECTED_SHAPES[Math.floor(rand() * 12)].toLowerCase()} `;
  };
  const pickWeight = () => (rand() < 0.65 ? pick(badWeights) : (rand() - 0.5) * 20);

  for (let i = 0; i < 500; i += 1) {
    const rec = createRecordingCanvas();
    assert.doesNotThrow(() => draw(rec.canvas, pickViseme(), pickViseme(), pickWeight()), `case #${i} threw`);
    assertBoundedEllipses(rec, i);
  }
});
