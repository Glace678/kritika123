/* 只记本机的显示选择。形状来自宿主实际预警，不按纹理颜色或输入预测来判敌友。 */
const valid = new Set(["standard", "protan", "deutan", "tritan"]);
const key = "kritika-p18-accessible-v1";
const percent = (n) => Number.isInteger(n) && n >= 0 && n <= 100;
function storageUnavailable(error) {
  return error?.name === "SecurityError" || error?.name === "QuotaExceededError";
}

export function readPrefs() {
  let value = {};
  try {
    value = JSON.parse(localStorage.getItem(key) || "{}");
  } catch (error) {
    if (!(error instanceof SyntaxError) && !storageUnavailable(error)) {
      throw error;
    }
  }
  if (!value || typeof value !== "object") {
    value = {};
  }
  return {
    mode: valid.has(value.mode) ? value.mode : "standard",
    strength: percent(value.strength) ? value.strength : 100,
    reduce: value.reduce === true,
  };
}
export function writePrefs(x) {
  if (!valid.has(x.mode) || !percent(x.strength)) {
    return false;
  }
  try {
    localStorage.setItem(
      key,
      JSON.stringify({
        mode: x.mode,
        strength: x.strength,
        reduce: x.reduce === true,
      }),
    );
    return true;
  } catch (error) {
    if (storageUnavailable(error)) {
      return false;
    }
    throw error;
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
