/* 【职责】专项验证 prefs.js 在存储异常、超长/畸形载荷、原型污染与非法入参下的全路径零崩溃容错契约。
 * 【上下游】直接导入 ./prefs.js，通过受控替换 globalThis.localStorage 与 Object.prototype 夹具执行离线断言。
 * 【不变量】每项测试结束后恢复 globalThis.localStorage 与 Object.prototype，不向磁盘写入或残留全局污染。
 * 【复核】node model_viewer_upgrade/p18_accessible_room/test_l176_prefs_resilience.mjs。 */
import assert from "node:assert/strict";
import { readPrefs, warningInk, writePrefs } from "./prefs.js";

const KEY = "kritika-p18-accessible-v1";
const DEFAULTS = { mode: "standard", strength: 100, reduce: false };

function withLocalStorage(descriptor, fn) {
  const original = Object.getOwnPropertyDescriptor(globalThis, "localStorage");
  if (descriptor === null) {
    delete globalThis.localStorage;
  } else {
    Object.defineProperty(globalThis, "localStorage", {
      configurable: true,
      ...descriptor,
    });
  }
  try {
    fn();
  } finally {
    if (original) {
      Object.defineProperty(globalThis, "localStorage", original);
    } else {
      delete globalThis.localStorage;
    }
  }
}

function makeMemoryStorage(initial = {}) {
  const store = new Map(Object.entries(initial));
  return {
    getItem(k) {
      return store.has(k) ? store.get(k) : null;
    },
    setItem(k, v) {
      store.set(k, String(v));
    },
    _store: store,
  };
}

function makeNamedError(name, message = name) {
  const err = new Error(message);
  err.name = name;
  return err;
}

// 1. Missing localStorage (ReferenceError / undefined)
withLocalStorage(null, () => {
  assert.deepEqual(readPrefs(), DEFAULTS);
  assert.equal(writePrefs({ mode: "protan", strength: 80, reduce: true }), false);
});

// 2. localStorage getter throwing SecurityError
withLocalStorage(
  {
    get() {
      throw makeNamedError("SecurityError", "storage denied");
    },
  },
  () => {
    assert.deepEqual(readPrefs(), DEFAULTS);
    assert.equal(writePrefs({ mode: "protan", strength: 80, reduce: false }), false);
  },
);

// 3. InvalidStateError on getItem / setItem
withLocalStorage(
  {
    value: {
      getItem() {
        throw makeNamedError("InvalidStateError", "storage in invalid state");
      },
      setItem() {
        throw makeNamedError("InvalidStateError", "storage in invalid state");
      },
    },
  },
  () => {
    assert.deepEqual(readPrefs(), DEFAULTS);
    assert.equal(writePrefs({ mode: "deutan", strength: 60, reduce: true }), false);
  },
);

// 4. NS_ERROR_FILE_CORRUPTED on getItem / setItem
withLocalStorage(
  {
    value: {
      getItem() {
        throw makeNamedError("NS_ERROR_FILE_CORRUPTED", "sqlite file corrupted");
      },
      setItem() {
        throw makeNamedError("NS_ERROR_FILE_CORRUPTED", "sqlite file corrupted");
      },
    },
  },
  () => {
    assert.deepEqual(readPrefs(), DEFAULTS);
    assert.equal(writePrefs({ mode: "tritan", strength: 40, reduce: false }), false);
  },
);

// 5. QuotaExceededError on getItem / setItem
withLocalStorage(
  {
    value: {
      getItem() {
        throw makeNamedError("QuotaExceededError", "quota exceeded");
      },
      setItem() {
        throw makeNamedError("QuotaExceededError", "quota exceeded");
      },
    },
  },
  () => {
    assert.deepEqual(readPrefs(), DEFAULTS);
    assert.equal(writePrefs({ mode: "protan", strength: 50, reduce: true }), false);
  },
);

// 6. Truncated / malformed JSON
withLocalStorage({ value: makeMemoryStorage({ [KEY]: '{"mode":"protan"' }) }, () => {
  assert.deepEqual(readPrefs(), DEFAULTS);
});

// 7. 2 MiB oversized payload & 4096-char boundary
{
  const twoMiB = '{"mode":"protan","pad":"' + "a".repeat(2 * 1024 * 1024) + '"}';
  withLocalStorage({ value: makeMemoryStorage({ [KEY]: twoMiB }) }, () => {
    assert.deepEqual(readPrefs(), DEFAULTS);
  });

  const prefix = '{"mode":"protan","strength":75,"reduce":true,"p":"';
  const suffix = '"}';
  const exact4096 = prefix + "x".repeat(4096 - prefix.length - suffix.length) + suffix;
  assert.equal(exact4096.length, 4096);
  withLocalStorage({ value: makeMemoryStorage({ [KEY]: exact4096 }) }, () => {
    assert.deepEqual(readPrefs(), { mode: "protan", strength: 75, reduce: true });
  });

  const over4096 = prefix + "x".repeat(4097 - prefix.length - suffix.length) + suffix;
  assert.equal(over4096.length, 4097);
  withLocalStorage({ value: makeMemoryStorage({ [KEY]: over4096 }) }, () => {
    assert.deepEqual(readPrefs(), DEFAULTS);
  });
}

// 8. JSON array & primitive payloads
for (const raw of ['["protan",50,true]', "[]", "null", "123", '"protan"', "true"]) {
  withLocalStorage({ value: makeMemoryStorage({ [KEY]: raw }) }, () => {
    assert.deepEqual(readPrefs(), DEFAULTS, `failed for payload: ${raw}`);
  });
}

// 9. __proto__ and constructor pollution keys in JSON
{
  const onlyProto = '{"__proto__":{"mode":"tritan","strength":10,"reduce":true,"polluted":true}}';
  withLocalStorage({ value: makeMemoryStorage({ [KEY]: onlyProto }) }, () => {
    assert.deepEqual(readPrefs(), DEFAULTS);
    assert.equal(Object.hasOwn(Object.prototype, "polluted"), false);
  });

  const mixedValidAndExtra =
    '{"mode":"protan","strength":80,"extra":1,"__proto__":{"polluted":true},"constructor":{"prototype":{"polluted":true}}}';
  withLocalStorage({ value: makeMemoryStorage({ [KEY]: mixedValidAndExtra }) }, () => {
    assert.deepEqual(readPrefs(), { mode: "protan", strength: 80, reduce: false });
    assert.equal(Object.hasOwn(Object.prototype, "polluted"), false);
  });
}

// 10. Pre-existing Object.prototype pollution (readPrefs & writePrefs isolation)
{
  Object.defineProperties(Object.prototype, {
    mode: { value: "tritan", configurable: true, writable: true },
    strength: { value: 42, configurable: true, writable: true },
    reduce: { value: true, configurable: true, writable: true },
  });
  try {
    withLocalStorage({ value: makeMemoryStorage() }, () => {
      assert.deepEqual(readPrefs(), DEFAULTS);
      assert.equal(writePrefs({}), false);
    });
    withLocalStorage({ value: makeMemoryStorage({ [KEY]: "{}" }) }, () => {
      assert.deepEqual(readPrefs(), DEFAULTS);
    });
    // Ensure prefs.js did not mutate Object.prototype
    assert.equal(Object.prototype.mode, "tritan");
    assert.equal(Object.prototype.strength, 42);
    assert.equal(Object.prototype.reduce, true);
  } finally {
    delete Object.prototype.mode;
    delete Object.prototype.strength;
    delete Object.prototype.reduce;
  }
}

// 11. Invalid field types inside valid JSON object
withLocalStorage(
  { value: makeMemoryStorage({ [KEY]: '{"mode":"invalid","strength":101,"reduce":"true"}' }) },
  () => {
    assert.deepEqual(readPrefs(), DEFAULTS);
  },
);

// 12. writePrefs invalid inputs (null / undefined / primitives / arrays / NaN / out-of-range)
{
  const storage = makeMemoryStorage();
  withLocalStorage({ value: storage }, () => {
    const invalidInputs = [
      null,
      undefined,
      "protan",
      123,
      true,
      [],
      ["protan", 50, true],
      {},
      { mode: "protan", strength: NaN, reduce: false },
      { mode: "protan", strength: -1, reduce: false },
      { mode: "protan", strength: 101, reduce: false },
      { mode: "protan", strength: 50.5, reduce: false },
      { mode: "protan", strength: "50", reduce: false },
      { mode: "protan", strength: Infinity, reduce: false },
      { mode: "unknown", strength: 50, reduce: false },
      { strength: 50, reduce: false },
      { mode: "protan", reduce: false },
    ];
    for (const input of invalidInputs) {
      assert.equal(writePrefs(input), false);
    }
    assert.equal(storage._store.size, 0);
  });
}

// 13. Normal persistence round-trip across all valid modes & boundaries
{
  const storage = makeMemoryStorage();
  withLocalStorage({ value: storage }, () => {
    const validCases = [
      { mode: "standard", strength: 0, reduce: false },
      { mode: "protan", strength: 50, reduce: true },
      { mode: "deutan", strength: 100, reduce: false },
      { mode: "tritan", strength: 1, reduce: true },
    ];
    for (const prefs of validCases) {
      assert.equal(writePrefs(prefs), true);
      assert.equal(storage._store.has(KEY), true);
      assert.deepEqual(readPrefs(), prefs);
    }
    // Non-boolean reduce is normalized to false on write
    assert.equal(writePrefs({ mode: "protan", strength: 25, reduce: "yes" }), true);
    assert.deepEqual(readPrefs(), { mode: "protan", strength: 25, reduce: false });
  });
}

// 14. warningInk compatibility
assert.equal(warningInk("#f5d17b", { mode: "standard", strength: 100, reduce: false }), "#f5d17b");
assert.equal(warningInk("#f5d17b", { mode: "protan", strength: 0, reduce: false }), "#f5d17b");
assert.equal(warningInk("#f5d17b", { mode: "protan", strength: 100, reduce: false }), "rgb(247,197,60)");
assert.equal(warningInk("#f5d17b", { mode: "tritan", strength: 100, reduce: false }), "rgb(242,194,161)");

console.log("prefs.js resilience: all 14 categories (storage faults, payload cap, prototype isolation, round-trip) pass");
