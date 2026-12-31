// 【职责】验证 ClientPerfMetrics.psm1 脏样本分类计数、有效样本选主交换链、max_ms 与卡顿占比契约。
// 【上下游】由 perf_display.mjs 回归入口或独立 node 命令调用；读取 tools/ClientPerfMetrics.psm1。
// 【不变量】脏行不得劫持主交换链，超大有限卡顿尖峰不被丢弃，全脏样本不除零，空文件仍返回 null。
// 【复核】node tools/tests_p20/test_l185_dirty_samples.mjs；含 pwsh 环境自动附加实跑自测。
import assert from "node:assert/strict";
import { mkdtempSync, readFileSync, rmSync } from "node:fs";
import { spawnSync } from "node:child_process";
import { tmpdir } from "node:os";
import path from "node:path";
import { fileURLToPath } from "node:url";

const PSM1_PATH = fileURLToPath(new URL("../ClientPerfMetrics.psm1", import.meta.url));
const DEFAULT_STUTTER_THRESHOLD_MS = 33.333;

function roundTo(value, digits) {
  const factor = 10 ** digits;
  return Math.round(value * factor) / factor;
}

function classifyFrameDuration(row) {
  const rawField = "MsBetweenPresents" in row ? row.MsBetweenPresents : row.FrameTime;
  if (rawField === undefined || rawField === null) {
    return { valid: false, reason: "nan_or_non_numeric", value: null };
  }
  const raw = String(rawField).trim();
  if (!raw) {
    return { valid: false, reason: "nan_or_non_numeric", value: null };
  }
  if (/^[+-]?inf(?:inity)?$/i.test(raw)) {
    return { valid: false, reason: "infinity", value: null };
  }
  if (/^[+-]?nan$/i.test(raw)) {
    return { valid: false, reason: "nan_or_non_numeric", value: null };
  }
  const value = Number(raw);
  if (Number.isNaN(value)) {
    return { valid: false, reason: "nan_or_non_numeric", value: null };
  }
  if (!Number.isFinite(value)) {
    return { valid: false, reason: "infinity", value: null };
  }
  if (value < 0) return { valid: false, reason: "negative", value: null };
  if (value === 0) return { valid: false, reason: "zero", value: null };
  return { valid: true, reason: null, value };
}

function parseSimpleCsv(csvText) {
  const lines = csvText.split(/\r?\n/).filter(line => line.length > 0);
  if (lines.length <= 1) return [];
  const headers = lines[0].split(",").map(h => h.trim());
  return lines.slice(1).map(line => {
    const cells = line.split(",");
    const row = {};
    for (let i = 0; i < headers.length; i++) {
      row[headers[i]] = cells[i] ?? "";
    }
    return row;
  });
}

function slowestFractionFps(sorted, fraction) {
  const limit = Math.ceil(sorted.length * fraction);
  let sum = 0;
  for (let offset = 1; offset <= limit; offset++) {
    sum += sorted[sorted.length - offset];
  }
  return roundTo(1000 / (sum / limit), 2);
}

function orderedRank(sorted, fraction) {
  const index = Math.ceil(sorted.length * fraction) - 1;
  return roundTo(sorted[index], 3);
}

function selectDominantSwapChain(groups) {
  let winner = null;
  for (const [key, group] of groups.entries()) {
    if (winner === null) {
      winner = key;
      continue;
    }
    const bestCount = groups.get(winner).samples.length;
    const candCount = group.samples.length;
    if (candCount > bestCount || (candCount === bestCount && key.toLowerCase() < winner.toLowerCase())) {
      winner = key;
    }
  }
  return winner;
}

function formatSummaryResult(samples, observed, stutterThresholdMs, invalid, totalRows) {
  const threshold = roundTo(stutterThresholdMs, 3);
  if (!samples.length) {
    return {
      slowest_point_one_percent_fps: null, samples: 0, observed_swapchains: observed,
      p50_ms: null, p95_ms: null, p99_ms: null, max_ms: null, avg_fps: null,
      slowest_one_percent_fps: null, stutter_threshold_ms: threshold,
      stutter_frames: 0, stutter_frame_ratio: null, invalid_samples: invalid, total_rows: totalRows
    };
  }
  samples.sort((a, b) => a - b);
  let sum = 0;
  let stutterFrames = 0;
  for (const sample of samples) {
    sum += sample;
    if (sample > stutterThresholdMs) stutterFrames++;
  }
  return {
    slowest_point_one_percent_fps: samples.length >= 1000 ? slowestFractionFps(samples, 0.001) : null,
    samples: samples.length,
    observed_swapchains: observed,
    p50_ms: orderedRank(samples, 0.5),
    p95_ms: orderedRank(samples, 0.95),
    p99_ms: orderedRank(samples, 0.99),
    max_ms: roundTo(samples[samples.length - 1], 3),
    avg_fps: roundTo(1000 / (sum / samples.length), 2),
    slowest_one_percent_fps: slowestFractionFps(samples, 0.01),
    stutter_threshold_ms: threshold,
    stutter_frames: stutterFrames,
    stutter_frame_ratio: roundTo(stutterFrames / samples.length, 6),
    invalid_samples: invalid,
    total_rows: totalRows
  };
}

function summarizeFrameCsv(csvText, stutterThresholdMs = DEFAULT_STUTTER_THRESHOLD_MS) {
  const rows = parseSimpleCsv(csvText);
  if (!rows.length) return null;
  const groups = new Map();
  let hasAddresses = false;
  const invalid = { total: 0, negative: 0, zero: 0, nan_or_non_numeric: 0, infinity: 0 };
  for (const row of rows) {
    const key = "SwapChainAddress" in row ? String(row.SwapChainAddress) : "";
    if ("SwapChainAddress" in row) hasAddresses = true;
    if (!groups.has(key)) groups.set(key, { rows: 0, samples: [] });
    const group = groups.get(key);
    group.rows++;
    const parsed = classifyFrameDuration(row);
    if (parsed.valid) {
      group.samples.push(parsed.value);
    } else {
      invalid.total++;
      invalid[parsed.reason]++;
    }
  }
  const winner = selectDominantSwapChain(groups);
  const observed = hasAddresses ? groups.size : 0;
  return formatSummaryResult(groups.get(winner).samples, observed, stutterThresholdMs, invalid, rows.length);
}

function checkPsm1SourceContracts() {
  const src = readFileSync(PSM1_PATH, "utf8");
  assert.doesNotMatch(src, /function\s+Get-FrameDurationMs\b/, "silent Get-FrameDurationMs should be replaced");
  assert.match(src, /function\s+Resolve-FrameDurationSample\b/, "structured sample classifier missing");
  for (const key of ["negative", "zero", "nan_or_non_numeric", "infinity"]) {
    assert.match(src, new RegExp(`\\b${key}\\b`), `missing dirty sample category: ${key}`);
  }
  assert.match(src, /\[double\]::IsNaN\(\$value\)/, "explicit NaN check required");
  assert.match(src, /\[double\]::IsInfinity\(\$value\)/, "explicit Infinity check required");
  assert.match(src, /function\s+Select-DominantSwapChain\b/, "dominant swapchain selector missing");
  assert.match(src, /\$Groups\[\$key\]\.samples\.Count/, "swapchain election must use valid samples.Count");
  assert.doesNotMatch(src, /\$groups\[\$key\]\.rows\s+-gt\s+\$groups\[\$winner\]\.rows/i,
    "raw row count must not elect dominant swapchain");
  assert.match(src, /OrdinalIgnoreCase\.Compare/, "case-insensitive tie-breaker must be preserved");
  assert.match(src, /\[double\]\$StutterThresholdMs\s*=\s*33\.333/, "default 33.333ms stutter threshold required");
  for (const field of [
    "max_ms", "avg_fps", "stutter_threshold_ms", "stutter_frames",
    "stutter_frame_ratio", "invalid_samples", "total_rows",
    "samples", "observed_swapchains", "p50_ms", "p95_ms", "p99_ms",
    "slowest_one_percent_fps", "slowest_point_one_percent_fps"
  ]) {
    assert.match(src, new RegExp(`\\b${field}\\s*=`), `missing Frame-Summary output field: ${field}`);
  }
  assert.match(src, /function\s+Test-ClientFrameDirtyCases\b/, "dirty-sample self-test helper missing");
}

function checkDirtyAndSpikeBehavior() {
  const csv = [
    "SwapChainAddress,MsBetweenPresents",
    "0xA,16", "0xA,300", "0xA,-5", "0xA,0", "0xA,NaN",
    "0xA,abc", "0xA,Infinity", "0xA,-Infinity", "0xA,", "0xA,+Infinity"
  ].join("\n");
  const summary = summarizeFrameCsv(csv);
  assert.equal(summary.samples, 2);
  assert.equal(summary.total_rows, 10);
  assert.equal(summary.observed_swapchains, 1);
  assert.equal(summary.max_ms, 300, "300ms shader compilation spike must never be dropped");
  assert.equal(summary.p50_ms, 16);
  assert.equal(summary.p99_ms, 300);
  assert.equal(summary.avg_fps, roundTo(1000 / 158, 2));
  assert.equal(summary.stutter_threshold_ms, 33.333);
  assert.equal(summary.stutter_frames, 1);
  assert.equal(summary.stutter_frame_ratio, 0.5);
  assert.deepEqual(summary.invalid_samples, {
    total: 8, negative: 1, zero: 1, nan_or_non_numeric: 3, infinity: 3
  });
}

function checkSwapChainHijackAndEdges() {
  const hijackRows = ["SwapChainAddress,MsBetweenPresents"];
  for (let i = 0; i < 499; i++) hijackRows.push("0xBAD,NaN");
  hijackRows.push("0xBAD,8");
  for (let i = 0; i < 400; i++) hijackRows.push("0xGOOD,16.6");
  const elected = summarizeFrameCsv(hijackRows.join("\n"));
  assert.equal(elected.samples, 400, "499 NaN + 1 valid must not beat 400 valid samples");
  assert.equal(elected.observed_swapchains, 2);
  assert.equal(elected.max_ms, 16.6);
  assert.equal(elected.avg_fps, roundTo(1000 / 16.6, 2));
  assert.equal(elected.stutter_frames, 0);
  assert.equal(elected.stutter_frame_ratio, 0);
  assert.equal(elected.total_rows, 900);
  assert.deepEqual(elected.invalid_samples, {
    total: 499, negative: 0, zero: 0, nan_or_non_numeric: 499, infinity: 0
  });

  const tieRows = ["SwapChainAddress,MsBetweenPresents"];
  for (let i = 0; i < 50; i++) tieRows.push("0xB,NaN");
  for (let i = 0; i < 10; i++) tieRows.push("0xB,20");
  for (let i = 0; i < 10; i++) tieRows.push("0xA,10");
  const tied = summarizeFrameCsv(tieRows.join("\n"));
  assert.equal(tied.samples, 10);
  assert.equal(tied.max_ms, 10, "equal valid-sample chains must break ties by name, not dirty rows");

  const allDirty = summarizeFrameCsv("MsBetweenPresents\n-1\n0\nNaN\nabc\nInfinity\n-Infinity");
  assert.equal(allDirty.samples, 0);
  assert.equal(allDirty.total_rows, 6);
  assert.equal(allDirty.p50_ms, null);
  assert.equal(allDirty.p95_ms, null);
  assert.equal(allDirty.p99_ms, null);
  assert.equal(allDirty.max_ms, null);
  assert.equal(allDirty.avg_fps, null);
  assert.equal(allDirty.slowest_one_percent_fps, null);
  assert.equal(allDirty.slowest_point_one_percent_fps, null);
  assert.equal(allDirty.stutter_frames, 0);
  assert.equal(allDirty.stutter_frame_ratio, null);
  assert.deepEqual(allDirty.invalid_samples, {
    total: 6, negative: 1, zero: 1, nan_or_non_numeric: 2, infinity: 2
  });

  assert.equal(summarizeFrameCsv("MsBetweenPresents\n"), null, "header-only CSV must return null");
  assert.equal(summarizeFrameCsv(""), null, "empty CSV must return null");
}

function tryRunPwshSelfTest() {
  const shell = process.platform === "win32" ? "powershell" : "pwsh";
  const probe = spawnSync(shell, ["-NoProfile", "-Command", "$PSVersionTable.PSVersion.ToString()"], {
    encoding: "utf8"
  });
  if (probe.error || probe.status !== 0) {
    return { ran: false, shell };
  }
  const dir = mkdtempSync(path.join(tmpdir(), "kritika-l185-"));
  try {
    const script = `Import-Module '${PSM1_PATH.replace(/'/g, "''")}' -DisableNameChecking -Force; ` +
      `Test-ClientFrameMetrics '${dir.replace(/'/g, "''")}'`;
    const run = spawnSync(shell, ["-NoProfile", "-Command", script], { encoding: "utf8" });
    assert.equal(run.status, 0, `PowerShell Test-ClientFrameMetrics failed:\n${run.stderr || run.stdout}`);
    return { ran: true, shell };
  } finally {
    rmSync(dir, { recursive: true, force: true });
  }
}

export function checkL185DirtySamples() {
  checkPsm1SourceContracts();
  checkDirtyAndSpikeBehavior();
  checkSwapChainHijackAndEdges();
  const pwsh = tryRunPwshSelfTest();
  const suffix = pwsh.ran ? ` (live ${pwsh.shell} self-test passed)` : ` (${pwsh.shell} unavailable on host; static + JS reference verified)`;
  console.log(`l185 dirty samples, valid-sample swapchain election, max_ms and stutter ratio pass${suffix}`);
}

const invokedPath = process.argv[1] ? path.resolve(process.argv[1]) : "";
if (invokedPath === fileURLToPath(import.meta.url)) {
  checkL185DirtySamples();
}
