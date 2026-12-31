// 【模块职责】验证 p18_viseme_room/player.js 的 cues 入口清洗与二分查找采样边界。
// 【上下游】直接导入 face.js 与 player.js 纯函数；输出 node:test 单元与 500 组 Fuzz 断言结果。
// 【不变量】无 DOM、无网络，覆盖空轨、乱序、重复、负时戳、非有限值、非法音素与自定义 hop_ms。
// 【修改指南】运行 `node --test test_l178_viseme_cues.mjs` 复测，不得弱化非有限值与单调性断言。
import test from "node:test";
import assert from "node:assert/strict";
import { VISEME_SHAPES, resolveVisemeIndex } from "./model_viewer_upgrade/p18_viseme_room/face.js";
import { normalizeClip, sampleClip } from "./model_viewer_upgrade/p18_viseme_room/player.js";

function createPrng(seed) {
  let state = seed >>> 0;
  return () => {
    state = (Math.imul(state, 1664525) + 1013904223) >>> 0;
    return state / 0x100000000;
  };
}

function assertClipInvariants(clip) {
  assert.ok(clip && typeof clip === "object");
  assert.ok(Number.isFinite(clip.hop_ms) && clip.hop_ms > 0);
  assert.equal(clip.shape_names.length, VISEME_SHAPES.length);
  for (const name of clip.shape_names) {
    assert.equal(typeof name, "string");
    assert.ok(name.length > 0);
  }
  assert.ok(Array.isArray(clip.cues) && clip.cues.length >= 1);
  assert.equal(clip.cues[0][0], 0);
  for (let i = 0; i < clip.cues.length; i += 1) {
    const [tick, kind, conf] = clip.cues[i];
    assert.ok(Number.isFinite(tick) && tick >= 0 && !Object.is(tick, -0));
    assert.ok(Number.isInteger(kind) && kind >= 0 && kind < VISEME_SHAPES.length);
    assert.ok(Number.isInteger(conf) && conf >= 0 && conf <= 15);
    if (i > 0) {
      assert.ok(tick > clip.cues[i - 1][0], "cues 时间戳必须严格递增");
    }
  }
}

function assertSampleInvariants(clip, ms) {
  const result = sampleClip(clip, ms);
  assert.equal(result.length, 4);
  const [a, b, t, conf] = result;
  assert.ok(Number.isInteger(a) && a >= 0 && a < VISEME_SHAPES.length);
  assert.ok(Number.isInteger(b) && b >= 0 && b < VISEME_SHAPES.length);
  assert.ok(Number.isFinite(t) && t >= 0 && t <= 1);
  assert.ok(Number.isInteger(conf) && conf >= 0 && conf <= 15);
  assert.notEqual(clip.shape_names[b], undefined);
  return result;
}

test("合法 .vsync 载荷零告警且采样结果与原实现一致", () => {
  const raw = {
    key: "reference-a",
    hop_ms: 10,
    shape_names: [...VISEME_SHAPES],
    cues: [
      [0, 0, 15],
      [12, 7, 14],
      [30, 11, 12]
    ]
  };
  const clip = normalizeClip(raw);
  assert.equal(clip.warnings, 0);
  assert.deepEqual(clip.cues, raw.cues);
  assert.deepEqual(sampleClip(clip, 0), [0, 0, 0, 15]);
  const mid = sampleClip(clip, 137.5);
  const expectedT = 0.5 * 0.5 * (3 - 2 * 0.5);
  assert.equal(mid[0], 0);
  assert.equal(mid[1], 7);
  assert.ok(Math.abs(mid[2] - expectedT) < 1e-12);
  assert.equal(mid[3], 14);
  assert.deepEqual(sampleClip(clip, 500), [7, 11, 1, 12]);
});

test("空 cues 与非对象载荷兜底为首帧静默且不崩溃", () => {
  for (const bad of [null, undefined, 42, "bad", [], {}, { cues: [] }, { cues: "nope" }]) {
    const clip = normalizeClip(bad);
    assertClipInvariants(clip);
    assert.deepEqual(clip.cues, [[0, 0, 0]]);
    assert.ok(clip.warnings >= 1);
    assert.deepEqual(assertSampleInvariants(clip, 0), [0, 0, 0, 0]);
    assert.deepEqual(assertSampleInvariants(clip, 120), [0, 0, 1, 0]);
  }
  assert.deepEqual(sampleClip(null, 50), [0, 0, 0, 0]);
  assert.deepEqual(sampleClip({ cues: [] }, 50), [0, 0, 0, 0]);
});

test("乱序关键帧稳定排序、重复时间戳保留最后一条且前置 tick=0 静默帧", () => {
  const clip = normalizeClip({
    key: "unsorted-dup",
    cues: [
      [20, 9, 10],
      [5, 7, 8],
      [5, 8, 12],
      [20, 11, 15]
    ]
  });
  assertClipInvariants(clip);
  assert.deepEqual(clip.cues, [
    [0, 0, 0],
    [5, 8, 12],
    [20, 11, 15]
  ]);
  assert.ok(clip.warnings >= 3);
  assert.deepEqual(sampleClip(clip, 25), [0, 0, 0.7142857142857143 ** 2 * (3 - 2 * 0.7142857142857143), 0]);
  assert.deepEqual(sampleClip(clip, 60)[1], 8);
  assert.deepEqual(sampleClip(clip, 240), [8, 11, 1, 15]);
});

test("负时间戳与 NaN/Infinity 时间戳被剔除；全负轨道兜底 [[0,0,0]]", () => {
  const allNegative = normalizeClip({
    cues: [
      [-10, 7, 15],
      [-1, 8, 12],
      [NaN, 9, 10],
      [Infinity, 10, 10],
      [-Infinity, 11, 10]
    ]
  });
  assertClipInvariants(allNegative);
  assert.deepEqual(allNegative.cues, [[0, 0, 0]]);
  assert.ok(allNegative.warnings >= 5);

  const mixed = normalizeClip({
    cues: [
      [-5, 7, 15],
      [NaN, 8, 14],
      [1e308, 9, 10],
      [-0, 1, 6],
      [10, 7, 12]
    ]
  });
  assertClipInvariants(mixed);
  assert.deepEqual(mixed.cues, [
    [0, 1, 6],
    [10, 7, 12]
  ]);
});

test("非法音素编号、未知字符串标签与原型键均安全映射至 REST", () => {
  assert.equal(resolveVisemeIndex("a"), 7);
  assert.equal(resolveVisemeIndex(" shch "), 6);
  assert.equal(resolveVisemeIndex("UNKNOWN"), 0);
  assert.equal(resolveVisemeIndex("__proto__"), 0);
  assert.equal(resolveVisemeIndex("toString"), 0);
  assert.equal(resolveVisemeIndex(-1), 0);
  assert.equal(resolveVisemeIndex(12), 0);
  assert.equal(resolveVisemeIndex(3.5), 0);
  assert.equal(resolveVisemeIndex(NaN), 0);

  const clip = normalizeClip({
    shape_names: ["BAD_SHORT"],
    cues: [
      [0, "shch", 20],
      [4, "UNKNOWN_TAG", -5],
      [8, "constructor", 7.6],
      [12, 99, NaN],
      [16, " e ", 15]
    ]
  });
  assertClipInvariants(clip);
  assert.deepEqual(clip.shape_names, [...VISEME_SHAPES]);
  assert.deepEqual(clip.cues, [
    [0, 6, 15],
    [4, 0, 0],
    [8, 0, 8],
    [12, 0, 0],
    [16, 8, 15]
  ]);
});

test("自定义 hop_ms 驱动二分查找与过渡比例，非法 hop_ms 回退 10ms", () => {
  const custom = normalizeClip({
    key: "custom-hop",
    hop_ms: 25,
    cues: [
      [0, 0, 0],
      [4, 7, 14],
      [8, 10, 15]
    ]
  });
  assert.equal(custom.hop_ms, 25);
  assert.equal(custom.warnings, 0);
  assert.equal(sampleClip(custom, 99)[1], 0);
  assert.equal(sampleClip(custom, 100)[1], 7);
  assert.equal(sampleClip(custom, 199)[1], 7);
  assert.equal(sampleClip(custom, 200)[1], 10);

  for (const badHop of [0, -10, NaN, Infinity, -Infinity, "25", null]) {
    const fallback = normalizeClip({ hop_ms: badHop, cues: [[0, 0, 0], [5, 7, 10]] });
    assert.equal(fallback.hop_ms, 10);
    assert.ok(fallback.warnings >= 1);
    assert.equal(sampleClip(fallback, 50)[1], 7);
  }
});

test("sampleClip 对负值与非有限 ms 安全钳制为 0", () => {
  const clip = normalizeClip({
    cues: [
      [0, 1, 9],
      [10, 7, 14]
    ]
  });
  for (const badMs of [-100, -0.01, NaN, Infinity, -Infinity, undefined, null, "100"]) {
    assert.deepEqual(assertSampleInvariants(clip, badMs), [0, 1, 0, 9]);
  }
});

function buildFuzzCue(rng) {
  const pick = Math.floor(rng() * 10);
  if (pick === 0) {
    return null;
  }
  if (pick === 1) {
    return "not-an-array";
  }
  const tickChoices = [
    -20,
    -0.5,
    0,
    Math.floor(rng() * 60),
    rng() * 40,
    NaN,
    Infinity,
    -Infinity,
    1e308,
    "10"
  ];
  const kindChoices = [
    -2,
    0,
    3,
    7,
    11,
    12,
    99,
    2.5,
    NaN,
    "A",
    " shch ",
    "unknown",
    "__proto__",
    "toString",
    null
  ];
  const confChoices = [-3, 0, 7, 15, 22, 4.4, NaN, Infinity, "8", undefined];
  return [
    tickChoices[Math.floor(rng() * tickChoices.length)],
    kindChoices[Math.floor(rng() * kindChoices.length)],
    confChoices[Math.floor(rng() * confChoices.length)]
  ];
}

function buildFuzzPayload(index, rng, hopChoices) {
  if (index % 25 === 0) {
    return null;
  }
  const cueCount = Math.floor(rng() * 20);
  const cues = [];
  for (let j = 0; j < cueCount; j += 1) {
    cues.push(buildFuzzCue(rng));
  }
  let key = "fuzz-" + index;
  if (index % 10 === 0) {
    key = "";
  }
  let shapeNames = undefined;
  if (index % 7 === 0) {
    shapeNames = ["ONLY_ONE"];
  }
  let rawCues = cues;
  if (index % 17 === 0) {
    rawCues = "broken";
  }
  return {
    key,
    hop_ms: hopChoices[Math.floor(rng() * hopChoices.length)],
    shape_names: shapeNames,
    cues: rawCues
  };
}

test("500 组综合 Fuzz 载荷零崩溃、单调二分查找恒成立且输出有限", () => {
  const rng = createPrng(1782026);
  const hopChoices = [10, 16, 20, 25, 0, -5, NaN, Infinity, "10", undefined];
  const msChoices = [-50, -0, 0, 12.5, 100, 9999, NaN, Infinity, -Infinity, undefined];

  for (let i = 0; i < 500; i += 1) {
    const raw = buildFuzzPayload(i, rng, hopChoices);
    const clip = normalizeClip(raw);
    assertClipInvariants(clip);
    for (const ms of msChoices) {
      assertSampleInvariants(clip, ms);
    }
    const sampleTimes = [0, 5, 25, 80, 250, 1200];
    let prevIndex = 0;
    for (const ms of sampleTimes) {
      const idx = clip.cues.findLastIndex((c) => c[0] * clip.hop_ms <= ms);
      assert.ok(idx >= prevIndex, "二分查找对应索引应随时间单调不减");
      prevIndex = idx;
      const [, kind] = assertSampleInvariants(clip, ms);
      assert.equal(kind, clip.cues[idx][1]);
    }
  }
});
