// 【职责】验证 prefs.js warningInk 在合法与畸形入参下的格式合规性、目标色保真与对地面对比度。
// 【上下游】直接导入 model_viewer_upgrade/p18_accessible_room/prefs.js，不修改画布调用方。
// 【不变量】所有输出严格为 #RRGGBB 或 rgb(0..255,0..255,0..255)，且对 #162630 背景对比度 >= 4.5:1。
// 【复核】node model_viewer_upgrade/p18_accessible_room/test_l176_warning_ink.mjs
import assert from "node:assert/strict";
import { warningInk } from "./prefs.js";

const GROUND_HEX = "#162630";
const FALLBACK_HEX = "#ff6b6b";
const HEX6_RE = /^#[0-9a-fA-F]{6}$/;
const RGB_RE = /^rgb\((\d{1,3}),(\d{1,3}),(\d{1,3})\)$/;

function parseColor(color) {
  assert.equal(typeof color, "string", "warningInk must return a string");
  if (HEX6_RE.test(color)) {
    return [
      parseInt(color.slice(1, 3), 16),
      parseInt(color.slice(3, 5), 16),
      parseInt(color.slice(5, 7), 16),
    ];
  }
  const match = RGB_RE.exec(color);
  assert.ok(match, `unexpected color format: ${color}`);
  const channels = match.slice(1).map(Number);
  for (const ch of channels) {
    assert.ok(Number.isInteger(ch) && ch >= 0 && ch <= 255, `channel out of range: ${color}`);
  }
  return channels;
}

function relativeLuminance([r, g, b]) {
  const linear = [r, g, b].map((v) => {
    const s = v / 255;
    return s <= 0.03928 ? s / 12.92 : Math.pow((s + 0.055) / 1.055, 2.4);
  });
  return 0.2126 * linear[0] + 0.7152 * linear[1] + 0.0722 * linear[2];
}

function contrastRatio(hexA, colorB) {
  const l1 = relativeLuminance(parseColor(hexA));
  const l2 = relativeLuminance(parseColor(colorB));
  const lighter = Math.max(l1, l2);
  const darker = Math.min(l1, l2);
  return (lighter + 0.05) / (darker + 0.05);
}

function assertValidAndReadable(output, label) {
  parseColor(output);
  const ratio = contrastRatio(GROUND_HEX, output);
  assert.ok(
    ratio >= 4.5,
    `${label}: contrast ${ratio.toFixed(2)}:1 against ${GROUND_HEX} is below 4.5:1 (output=${output})`,
  );
}

// 1. Valid inputs: byte-for-byte compatibility & original compensation targets
const validCases = [
  ["#ff6b6b", { mode: "standard", strength: 100 }, "#ff6b6b"],
  ["#ff6b6b", { mode: "standard", strength: 0 }, "#ff6b6b"],
  ["#ff6b6b", { mode: "protan", strength: 0 }, "#ff6b6b"],
  ["#ff6b6b", { mode: "deutan", strength: 0 }, "#ff6b6b"],
  ["#ff6b6b", { mode: "tritan", strength: 0 }, "#ff6b6b"],
  ["#ff6b6b", { mode: "protan", strength: 50 }, "rgb(251,152,84)"],
  ["#ff6b6b", { mode: "deutan", strength: 50 }, "rgb(251,152,84)"],
  ["#ff6b6b", { mode: "tritan", strength: 50 }, "rgb(249,151,134)"],
  ["#ff6b6b", { mode: "protan", strength: 100 }, "rgb(247,197,60)"],
  ["#ff6b6b", { mode: "deutan", strength: 100 }, "rgb(247,197,60)"],
  ["#ff6b6b", { mode: "tritan", strength: 100 }, "rgb(242,194,161)"],
  ["#f5d17b", { mode: "standard", strength: 100 }, "#f5d17b"],
  ["#f5d17b", { mode: "protan", strength: 100 }, "rgb(247,197,60)"],
  ["#f5d17b", { mode: "tritan", strength: 100 }, "rgb(242,194,161)"],
];

for (const [base, prefs, expected] of validCases) {
  const actual = warningInk(base, prefs);
  assert.equal(actual, expected, `valid case (${base}, ${JSON.stringify(prefs)})`);
  assertValidAndReadable(actual, `valid ${base} ${prefs.mode} ${prefs.strength}`);
}

// 2. Null-prototype plain object prefs works normally
const nullProtoPrefs = Object.assign(Object.create(null), { mode: "tritan", strength: 100 });
assert.equal(warningInk("#ff6b6b", nullProtoPrefs), "rgb(242,194,161)");

// 3. 3-digit hex expansion (#RGB -> #RRGGBB)
assert.equal(warningInk("#f66", { mode: "standard", strength: 100 }), "#ff6666");
assertValidAndReadable(warningInk("#f66", { mode: "standard", strength: 100 }), "hex3 standard");
assert.equal(warningInk("#f66", { mode: "protan", strength: 50 }), "rgb(251,150,81)");
assertValidAndReadable(warningInk("#f66", { mode: "protan", strength: 50 }), "hex3 protan 50");
assert.equal(warningInk("#F66", { mode: "protan", strength: 0 }), "#FF6666");
assertValidAndReadable(warningInk("#F66", { mode: "protan", strength: 0 }), "hex3 uppercase");

// 4. Malformed base inputs fall back to #ff6b6b
const badBases = [null, undefined, 123, {}, [], "", "not-a-color", "#12345", "#1234567", "#gggggg", "ff6b6b", " #ff6b6b "];
for (const badBase of badBases) {
  const stdOut = warningInk(badBase, { mode: "standard", strength: 100 });
  assert.equal(stdOut, FALLBACK_HEX, `badBase=${String(badBase)} standard`);
  assertValidAndReadable(stdOut, `badBase=${String(badBase)} standard`);

  const protanOut = warningInk(badBase, { mode: "protan", strength: 100 });
  assert.equal(protanOut, "rgb(247,197,60)", `badBase=${String(badBase)} protan 100`);
  assertValidAndReadable(protanOut, `badBase=${String(badBase)} protan 100`);

  const nullPrefsOut = warningInk(badBase, null);
  assert.equal(nullPrefsOut, FALLBACK_HEX, `badBase=${String(badBase)} null prefs`);
  assertValidAndReadable(nullPrefsOut, `badBase=${String(badBase)} null prefs`);
}

// 5. Malformed prefs, unknown mode, inherited properties, and invalid strength
const inheritedPrefs = Object.create({ mode: "protan", strength: 100 });
const badPrefsList = [
  null,
  undefined,
  "protan",
  42,
  true,
  [],
  new Date(),
  {},
  inheritedPrefs,
  { mode: "unknown", strength: 100 },
  { mode: "achroma", strength: 50 },
  { mode: "__proto__", strength: 100 },
  { mode: "toString", strength: 100 },
  { strength: 100 },
  { mode: "protan" },
  { mode: "protan", strength: undefined },
  { mode: "protan", strength: null },
  { mode: "protan", strength: NaN },
  { mode: "protan", strength: -10 },
  { mode: "protan", strength: 500 },
  { mode: "protan", strength: 101 },
  { mode: "protan", strength: 50.5 },
  { mode: "protan", strength: "50" },
  { mode: "protan", strength: Infinity },
  { mode: "protan", strength: -Infinity },
  { mode: "tritan", strength: NaN },
  { mode: "tritan", strength: 500 },
];

for (const badPrefs of badPrefsList) {
  const out = warningInk("#ff6b6b", badPrefs);
  assert.equal(out, "#ff6b6b", `badPrefs=${String(badPrefs)} should fall back to safe base`);
  assertValidAndReadable(out, `badPrefs=${String(badPrefs)}`);
}

console.log("test_l176_warning_ink: all valid, boundary, malformed, and WCAG contrast checks passed");
