/* 【职责】读写本机无障碍显示偏好与预警配色；形状来自宿主实际预警，不按纹理颜色或输入预测判敌友。
 * 【上下游】被 room.js 与 p18_sparring/paint.js 导入；底层读写 globalThis.localStorage 键 kritika-p18-accessible-v1。
 * 【不变量】全路径零未捕获异常；拒绝超长载荷、数组与原型链继承属性，异常时安全回退默认配置。
 * 【复核】node model_viewer_upgrade/p18_accessible_room/test_l176_prefs_resilience.mjs && node tools/tests_p20/perf_display.mjs。 */
const valid = new Set(["standard", "protan", "deutan", "tritan"]);
const key = "kritika-p18-accessible-v1";
const MAX_PREFS_LENGTH = 4096;
const percent = (n) => Number.isInteger(n) && n >= 0 && n <= 100;

function defaultPrefs() {
  return { mode: "standard", strength: 100, reduce: false };
}

function isRecord(value) {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

function readRawPref() {
  try {
    const storage = globalThis.localStorage;
    if (!storage || typeof storage.getItem !== "function") {
      return null;
    }
    return storage.getItem(key);
  } catch {
    return null;
  }
}

export function readPrefs() {
  const raw = readRawPref();
  if (typeof raw !== "string" || raw.length === 0 || raw.length > MAX_PREFS_LENGTH) {
    return defaultPrefs();
  }
  let value;
  try {
    value = JSON.parse(raw);
  } catch {
    return defaultPrefs();
  }
  if (!isRecord(value)) {
    return defaultPrefs();
  }
  const hasMode = Object.hasOwn(value, "mode") && valid.has(value.mode);
  const hasStrength = Object.hasOwn(value, "strength") && percent(value.strength);
  const reduce = Object.hasOwn(value, "reduce") && value.reduce === true;
  return {
    mode: hasMode ? value.mode : "standard",
    strength: hasStrength ? value.strength : 100,
    reduce,
  };
}

export function writePrefs(x) {
  if (!isRecord(x)) {
    return false;
  }
  if (!Object.hasOwn(x, "mode") || !valid.has(x.mode)) {
    return false;
  }
  if (!Object.hasOwn(x, "strength") || !percent(x.strength)) {
    return false;
  }
  const payload = JSON.stringify({
    mode: x.mode,
    strength: x.strength,
    reduce: Object.hasOwn(x, "reduce") && x.reduce === true,
  });
  try {
    const storage = globalThis.localStorage;
    if (!storage || typeof storage.setItem !== "function") {
      return false;
    }
    storage.setItem(key, payload);
    return true;
  } catch {
    return false;
  }
}
export function warningInk(base, prefs) {
  if (prefs.mode === "standard" || prefs.strength === 0) {
    return base;
  }
  // Byte colours match full-strength static palettes; warning edge remains explicit, with/without storage.
  const target = prefs.mode === "tritan" ? [242, 194, 161] : [247, 197, 60];
  const start = [0, 1, 2].map((k) =>
    parseInt(base.slice(1 + 2 * k, 3 + 2 * k), 16),
  );
  const p = prefs.strength / 100;
  return (
    "rgb(" +
    start.map((v, i) => Math.round(v + (target[i] - v) * p)).join(",") +
    ")"
  );
}
