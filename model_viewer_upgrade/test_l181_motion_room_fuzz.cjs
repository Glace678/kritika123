"use strict";

const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");

const ROOM_JS_PATH = path.join(__dirname, "p18_motion_room", "room.js");
const ROOM_JS_CODE = fs.readFileSync(ROOM_JS_PATH, "utf8");

function createMockEnv(fetchImpl) {
  const listeners = { row: {}, mode: {} };
  const elements = {
    plot: {
      width: 620,
      height: 340,
      getContext() {
        return {
          strokeStyle: "",
          lineWidth: 0,
          setLineDash() {},
          beginPath() {},
          moveTo() {},
          lineTo() {},
          arc() {},
          stroke() {},
          clearRect() {},
        };
      },
    },
    row: {
      min: "0",
      max: "0",
      value: "0",
      disabled: false,
      addEventListener(type, fn) {
        listeners.row[type] = fn;
      },
    },
    mode: {
      value: "walk",
      disabled: false,
      addEventListener(type, fn) {
        listeners.mode[type] = fn;
      },
    },
    status: { textContent: "未绑定数据" },
    scope: { textContent: "" },
  };

  const requests = [];
  const sandbox = {
    document: {
      getElementById(id) {
        return elements[id];
      },
    },
    fetch(url) {
      requests.push(url);
      return fetchImpl(url);
    },
    Error,
    Number,
    Math,
    Array,
    Object,
    String,
    Promise,
  };
  return { elements, listeners, requests, sandbox };
}

function flushMicrotasks() {
  return new Promise((resolve) => setImmediate(resolve));
}

async function runRoom(fetchImpl) {
  const env = createMockEnv(fetchImpl);
  vm.runInNewContext(ROOM_JS_CODE, env.sandbox, { filename: "room.js" });
  await flushMicrotasks();
  await flushMicrotasks();
  return env;
}

function okJson(payload) {
  return Promise.resolve({
    ok: true,
    status: 200,
    json: () => Promise.resolve(payload),
  });
}

function sampleFrame(frameNo, withMatch) {
  return {
    observed: {
      frame: frameNo,
      path: [
        [0.1, 0.0],
        [0.2, 0.0],
        [0.3, 0.0],
      ],
      heels: [
        [0.0, -0.1],
        [0.0, 0.1],
      ],
    },
    match: withMatch
      ? {
          frame: frameNo + 10,
          cost: 0.123,
          pose: {
            path: [
              [0.1, 0.0],
              [0.2, 0.0],
              [0.3, 0.0],
            ],
            heels: [
              [0.0, -0.1],
              [0.0, 0.1],
            ],
          },
        }
      : null,
    transition: { state: withMatch ? "C2" : "bypass" },
  };
}

const MALFORMED_META_CASES = [
  // Zero holdout windows (valid schema, empty observation window)
  { name: "zero_holdout", meta: { train: { rows: 120, rate_hz: 60 }, holdout: { rows: 0, rate_hz: 60 } }, expectZeroMsg: true },
  { name: "zero_both_rows", meta: { train: { rows: 0, rate_hz: 30 }, holdout: { rows: 0, rate_hz: 30 } }, expectZeroMsg: true },
  { name: "neg_zero_holdout", meta: { train: { rows: 10, rate_hz: 60 }, holdout: { rows: -0, rate_hz: 60 } }, expectZeroMsg: true },
  // Negative rows
  { name: "neg_holdout_rows_1", meta: { train: { rows: 10, rate_hz: 60 }, holdout: { rows: -1, rate_hz: 60 } } },
  { name: "neg_holdout_rows_100", meta: { train: { rows: 10, rate_hz: 60 }, holdout: { rows: -100, rate_hz: 60 } } },
  { name: "neg_train_rows_1", meta: { train: { rows: -1, rate_hz: 60 }, holdout: { rows: 10, rate_hz: 60 } } },
  { name: "neg_both_rows", meta: { train: { rows: -5, rate_hz: 60 }, holdout: { rows: -5, rate_hz: 60 } } },
  // Non-integer / out-of-bound rows
  { name: "float_holdout_rows", meta: { train: { rows: 10, rate_hz: 60 }, holdout: { rows: 2.5, rate_hz: 60 } } },
  { name: "float_train_rows", meta: { train: { rows: 1.1, rate_hz: 60 }, holdout: { rows: 10, rate_hz: 60 } } },
  { name: "huge_holdout_rows", meta: { train: { rows: 10, rate_hz: 60 }, holdout: { rows: 1e6 + 1, rate_hz: 60 } } },
  { name: "huge_train_rows", meta: { train: { rows: 1e6 + 1, rate_hz: 60 }, holdout: { rows: 10, rate_hz: 60 } } },
  { name: "unsafe_int_rows", meta: { train: { rows: 10, rate_hz: 60 }, holdout: { rows: Number.MAX_SAFE_INTEGER + 1, rate_hz: 60 } } },
  // NaN / Infinity rows
  { name: "nan_holdout_rows", meta: { train: { rows: 10, rate_hz: 60 }, holdout: { rows: Number.NaN, rate_hz: 60 } } },
  { name: "inf_holdout_rows", meta: { train: { rows: 10, rate_hz: 60 }, holdout: { rows: Number.POSITIVE_INFINITY, rate_hz: 60 } } },
  { name: "ninf_holdout_rows", meta: { train: { rows: 10, rate_hz: 60 }, holdout: { rows: Number.NEGATIVE_INFINITY, rate_hz: 60 } } },
  { name: "nan_train_rows", meta: { train: { rows: Number.NaN, rate_hz: 60 }, holdout: { rows: 10, rate_hz: 60 } } },
  { name: "inf_train_rows", meta: { train: { rows: Number.POSITIVE_INFINITY, rate_hz: 60 }, holdout: { rows: 10, rate_hz: 60 } } },
  // Wrong-type rows
  { name: "string_holdout_rows", meta: { train: { rows: 10, rate_hz: 60 }, holdout: { rows: "10", rate_hz: 60 } } },
  { name: "null_holdout_rows", meta: { train: { rows: 10, rate_hz: 60 }, holdout: { rows: null, rate_hz: 60 } } },
  { name: "undef_holdout_rows", meta: { train: { rows: 10, rate_hz: 60 }, holdout: { rate_hz: 60 } } },
  { name: "bool_holdout_rows", meta: { train: { rows: 10, rate_hz: 60 }, holdout: { rows: true, rate_hz: 60 } } },
  { name: "string_train_rows", meta: { train: { rows: "10", rate_hz: 60 }, holdout: { rows: 10, rate_hz: 60 } } },
  // Zero / negative / out-of-bound rate_hz
  { name: "zero_holdout_rate", meta: { train: { rows: 10, rate_hz: 60 }, holdout: { rows: 10, rate_hz: 0 } } },
  { name: "zero_train_rate", meta: { train: { rows: 10, rate_hz: 0 }, holdout: { rows: 10, rate_hz: 60 } } },
  { name: "neg_holdout_rate", meta: { train: { rows: 10, rate_hz: 60 }, holdout: { rows: 10, rate_hz: -60 } } },
  { name: "neg_train_rate", meta: { train: { rows: 10, rate_hz: -30 }, holdout: { rows: 10, rate_hz: 60 } } },
  { name: "huge_holdout_rate", meta: { train: { rows: 10, rate_hz: 60 }, holdout: { rows: 10, rate_hz: 1e4 + 1 } } },
  { name: "huge_train_rate", meta: { train: { rows: 10, rate_hz: 1e5 }, holdout: { rows: 10, rate_hz: 60 } } },
  // NaN / Infinity / wrong-type rate_hz
  { name: "nan_holdout_rate", meta: { train: { rows: 10, rate_hz: 60 }, holdout: { rows: 10, rate_hz: Number.NaN } } },
  { name: "inf_holdout_rate", meta: { train: { rows: 10, rate_hz: 60 }, holdout: { rows: 10, rate_hz: Number.POSITIVE_INFINITY } } },
  { name: "ninf_holdout_rate", meta: { train: { rows: 10, rate_hz: 60 }, holdout: { rows: 10, rate_hz: Number.NEGATIVE_INFINITY } } },
  { name: "nan_train_rate", meta: { train: { rows: 10, rate_hz: Number.NaN }, holdout: { rows: 10, rate_hz: 60 } } },
  { name: "string_holdout_rate", meta: { train: { rows: 10, rate_hz: 60 }, holdout: { rows: 10, rate_hz: "60" } } },
  { name: "null_holdout_rate", meta: { train: { rows: 10, rate_hz: 60 }, holdout: { rows: 10, rate_hz: null } } },
  { name: "undef_train_rate", meta: { train: { rows: 10 }, holdout: { rows: 10, rate_hz: 60 } } },
  { name: "bool_train_rate", meta: { train: { rows: 10, rate_hz: true }, holdout: { rows: 10, rate_hz: 60 } } },
  // Missing / non-object top-level or sections
  { name: "null_meta", meta: null },
  { name: "undef_meta", meta: undefined },
  { name: "array_meta", meta: [] },
  { name: "primitive_meta", meta: "bad" },
  { name: "empty_meta", meta: {} },
  { name: "missing_holdout", meta: { train: { rows: 10, rate_hz: 60 } } },
  { name: "missing_train", meta: { holdout: { rows: 10, rate_hz: 60 } } },
  { name: "null_holdout", meta: { train: { rows: 10, rate_hz: 60 }, holdout: null } },
  { name: "array_holdout", meta: { train: { rows: 10, rate_hz: 60 }, holdout: [10, 60] } },
  { name: "array_train", meta: { train: [10, 60], holdout: { rows: 10, rate_hz: 60 } } },
];

async function testMalformedMetaFuzz() {
  assert.ok(MALFORMED_META_CASES.length >= 40, "expected at least 40 malformed meta cases");
  for (const tc of MALFORMED_META_CASES) {
    const env = await runRoom((url) => {
      assert.equal(url, "meta", `${tc.name}: must not fetch ${url}`);
      return okJson(tc.meta);
    });
    const maxNum = Number(env.elements.row.max);
    assert.ok(Number.isFinite(maxNum) && maxNum >= 0, `${tc.name}: row.max=${env.elements.row.max}`);
    assert.equal(env.elements.row.value, "0", `${tc.name}: row.value must stay 0`);
    assert.equal(env.elements.row.disabled, true, `${tc.name}: #row must be disabled`);
    assert.equal(env.elements.mode.disabled, true, `${tc.name}: #mode must be disabled`);
    assert.deepEqual(env.requests, ["meta"], `${tc.name}: must not issue frame requests`);
    if (tc.expectZeroMsg) {
      assert.equal(env.elements.status.textContent, "当前无独立观测窗可对照", `${tc.name}: status`);
      assert.match(env.elements.scope.textContent, /独立观测 0 窗/, `${tc.name}: scope`);
    } else {
      assert.equal(env.elements.status.textContent, "元信息格式或数值范围无效", `${tc.name}: status`);
    }
  }
}

async function testUnboundAndTransportErrors() {
  // Unbound 404
  const env404 = await runRoom(() => Promise.resolve({ ok: false, status: 404 }));
  assert.equal(env404.elements.row.disabled, true);
  assert.equal(env404.elements.mode.disabled, true);
  assert.equal(env404.elements.row.max, "0");
  assert.equal(env404.elements.status.textContent, "无法读取所选步态（HTTP 404）");
  assert.deepEqual(env404.requests, ["meta"]);

  // Malformed JSON (SyntaxError must be sanitized to Chinese)
  const envBadJson = await runRoom(() =>
    Promise.resolve({
      ok: true,
      status: 200,
      json: () => Promise.reject(new SyntaxError("Unexpected token < in JSON")),
    }),
  );
  assert.equal(envBadJson.elements.row.disabled, true);
  assert.equal(envBadJson.elements.mode.disabled, true);
  assert.equal(envBadJson.elements.status.textContent, "无法初始化步迹对照数据");
  assert.doesNotMatch(envBadJson.elements.status.textContent, /SyntaxError|Unexpected/);

  // Network error (TypeError must be sanitized to Chinese)
  const envNetErr = await runRoom(() => Promise.reject(new TypeError("Failed to fetch")));
  assert.equal(envNetErr.elements.row.disabled, true);
  assert.equal(envNetErr.elements.mode.disabled, true);
  assert.equal(envNetErr.elements.status.textContent, "无法初始化步迹对照数据");
}

async function testPendingInitialDisabled() {
  let resolveMeta;
  const pendingPromise = new Promise((resolve) => {
    resolveMeta = resolve;
  });
  const env = createMockEnv((url) => {
    if (url === "meta") {
      return pendingPromise;
    }
    return okJson(sampleFrame(0, true));
  });
  vm.runInNewContext(ROOM_JS_CODE, env.sandbox, { filename: "room.js" });
  // Immediately before meta resolves, controls must be disabled
  assert.equal(env.elements.row.disabled, true, "row must be disabled while awaiting meta");
  assert.equal(env.elements.mode.disabled, true, "mode must be disabled while awaiting meta");
  assert.deepEqual(env.requests, ["meta"]);

  resolveMeta({
    ok: true,
    status: 200,
    json: () => Promise.resolve({ train: { rows: 50, rate_hz: 60 }, holdout: { rows: 5, rate_hz: 60 } }),
  });
  await flushMicrotasks();
  await flushMicrotasks();
  assert.equal(env.elements.row.disabled, false);
  assert.equal(env.elements.mode.disabled, false);
  assert.equal(env.elements.row.max, "4");
  assert.deepEqual(env.requests, ["meta", "frame/walk/0"]);
}

async function testSingleFrameValidDataset() {
  const env = await runRoom((url) => {
    if (url === "meta") {
      return okJson({ train: { rows: 20, rate_hz: 60 }, holdout: { rows: 1, rate_hz: 60 } });
    }
    if (url === "frame/walk/0") {
      return okJson(sampleFrame(100, true));
    }
    if (url === "frame/combat/0") {
      return okJson(sampleFrame(100, false));
    }
    throw new Error(`unexpected request: ${url}`);
  });
  assert.equal(env.elements.row.min, "0");
  assert.equal(env.elements.row.max, "0");
  assert.equal(env.elements.row.disabled, false);
  assert.equal(env.elements.mode.disabled, false);
  assert.match(env.elements.status.textContent, /观测源帧 100｜候选源帧 110/);

  // Switch mode to combat bypass on single-frame dataset
  env.elements.mode.value = "combat";
  await env.listeners.mode.change();
  assert.match(env.elements.status.textContent, /观测源帧 100｜原片旁路/);
  assert.deepEqual(env.requests, ["meta", "frame/walk/0", "frame/combat/0"]);
}

async function main() {
  await testMalformedMetaFuzz();
  await testUnboundAndTransportErrors();
  await testPendingInitialDisabled();
  await testSingleFrameValidDataset();
  console.log(
    JSON.stringify({
      ok: true,
      malformed_meta_cases: MALFORMED_META_CASES.length,
      extra_suites: ["unbound_and_transport", "pending_initial_disabled", "single_frame_valid"],
    }),
  );
}

main().catch((err) => {
  console.error(err);
  process.exit(1);
});
