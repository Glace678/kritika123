// 【职责】提供与 ClientPerfMetrics.psm1 同构的高精度 R-7 分位数与 1%-low 数学铁尺及跨端门禁。
// 【上下游】只读校验 model_viewer_upgrade/p18_sparring/perf_meter.js 与 PowerShell 模块，不改写禁区。
// 【不变量】正样本恒满足 p50<=p95<=p99<=max 与 1%-low<=avg_fps，空序列返回 null，误差上限 1e-6。
// 【复核】node tools/tests_p20/test_l185_math_ruler.mjs 或随 perf_display.mjs 一并运行。
import assert from "node:assert/strict";
import { spawnSync } from "node:child_process";
import { existsSync, mkdtempSync, rmSync, writeFileSync } from "node:fs";
import { homedir, tmpdir } from "node:os";
import { join } from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";
import { Meter } from "../../model_viewer_upgrade/p18_sparring/perf_meter.js";

const EPSILON = 1e-6;

export function orderedFrameRank(sorted, fraction, method = "R7") {
  if (!Array.isArray(sorted) || sorted.length === 0) {
    return null;
  }
  const p = Math.max(0, Math.min(1, Number(fraction)));
  if (method === "NearestRank") {
    const rawIndex = Math.ceil(sorted.length * p) - 1;
    const index = Math.max(0, Math.min(sorted.length - 1, rawIndex));
    return Number(sorted[index]);
  }
  const pos = (sorted.length - 1) * p;
  const lo = Math.max(0, Math.min(sorted.length - 1, Math.floor(pos)));
  const hi = Math.max(0, Math.min(sorted.length - 1, Math.ceil(pos)));
  if (lo === hi) {
    return Number(sorted[lo]);
  }
  const weight = pos - lo;
  return Number(sorted[lo]) + weight * (Number(sorted[hi]) - Number(sorted[lo]));
}

export function percentile(samples, ratio, method = "R7") {
  if (!Array.isArray(samples) || samples.length === 0) {
    return null;
  }
  const ordered = samples
    .filter((v) => typeof v === "number" && Number.isFinite(v))
    .sort((a, b) => a - b);
  return orderedFrameRank(ordered, ratio, method);
}

export function slowestFractionFps(sorted, fraction) {
  if (!Array.isArray(sorted) || sorted.length === 0 || fraction <= 0) {
    return null;
  }
  const limit = Math.max(1, Math.min(sorted.length, Math.ceil(sorted.length * fraction)));
  let sum = 0;
  for (let offset = 1; offset <= limit; offset++) {
    sum += Number(sorted[sorted.length - offset]);
  }
  if (sum <= 0) {
    return null;
  }
  return (1000 * limit) / sum;
}

export function summarizeFrameTimes(samples) {
  if (!Array.isArray(samples) || samples.length === 0) {
    return null;
  }
  const valid = samples
    .filter((v) => typeof v === "number" && Number.isFinite(v) && v > 0)
    .sort((a, b) => a - b);
  if (valid.length === 0) {
    return null;
  }
  let totalMs = 0;
  for (const duration of valid) {
    totalMs += duration;
  }
  const pointOne = valid.length >= 1000 ? slowestFractionFps(valid, 0.001) : null;
  return {
    samples: valid.length,
    avg_fps: (1000 * valid.length) / totalMs,
    max_ms: valid[valid.length - 1],
    p50_ms: orderedFrameRank(valid, 0.5),
    p95_ms: orderedFrameRank(valid, 0.95),
    p99_ms: orderedFrameRank(valid, 0.99),
    slowest_one_percent_fps: slowestFractionFps(valid, 0.01),
    slowest_point_one_percent_fps: pointOne,
  };
}

export function auditPerfMeterCalibration(samples) {
  const ruler = summarizeFrameTimes(samples);
  const meter = new Meter();
  let timestamp = 1000;
  for (const duration of samples) {
    if (typeof duration === "number" && Number.isFinite(duration) && duration > 0) {
      meter.raf.push(duration, timestamp);
      timestamp += 16;
    }
  }
  const observed = meter.current(timestamp);
  const observed1Pct = observed.raf_1pct_low_fps;
  const observedAvg = observed.raf_fps;
  const violated =
    observed1Pct !== null && observedAvg !== null && observed1Pct > observedAvg + 1e-9;
  const deltaFps =
    ruler && observed1Pct !== null ? Math.abs(observed1Pct - ruler.slowest_one_percent_fps) : 0;
  return {
    monotonicity_violated: violated,
    ruler_1pct_low_fps: ruler ? ruler.slowest_one_percent_fps : null,
    ruler_avg_fps: ruler ? ruler.avg_fps : null,
    perf_meter_1pct_low_fps: observed1Pct,
    perf_meter_avg_fps: observedAvg,
    delta_fps: deltaFps,
  };
}

function makeDataset(name, samples, expected) {
  return { name, samples, expected };
}

function buildReferenceDatasets() {
  const uniform120 = Array.from({ length: 120 }, () => 16);
  const linear100 = Array.from({ length: 100 }, (_, idx) => idx + 1);
  const spike300 = Array.from({ length: 119 }, () => 16).concat([300]);
  const combatBurst = [
    14.5, 85.0, 16.0, 12.25, 16.5, 42.5, 15.0, 140.0, 16.25, 13.75,
    18.0, 15.5, 22.0, 16.0, 11.5, 19.5, 64.0, 15.75, 16.0, 14.0,
  ];
  const sortedBurst = [...combatBurst].sort((a, b) => a - b);
  const burstSum = combatBurst.reduce((acc, v) => acc + v, 0);
  const frame60 = 16.666666666666668;
  return [
    makeDataset("empty", [], null),
    makeDataset("single_frame", [frame60], {
      samples: 1, p50_ms: frame60, p95_ms: frame60, p99_ms: frame60,
      max_ms: frame60, avg_fps: 60, slowest_one_percent_fps: 60,
    }),
    makeDataset("uniform_120", uniform120, {
      samples: 120, p50_ms: 16, p95_ms: 16, p99_ms: 16,
      max_ms: 16, avg_fps: 62.5, slowest_one_percent_fps: 62.5,
    }),
    makeDataset("linear_1_to_100", linear100, {
      samples: 100, p50_ms: 50.5, p95_ms: 95.05, p99_ms: 99.01,
      max_ms: 100, avg_fps: 100000 / 5050, slowest_one_percent_fps: 10,
    }),
    makeDataset("spike_300ms_120", spike300, {
      samples: 120, p50_ms: 16, p95_ms: 16, p99_ms: 16,
      max_ms: 300, avg_fps: 120000 / 2204, slowest_one_percent_fps: 1000 / 158,
    }),
    makeDataset("unsorted_combat_burst", combatBurst, {
      samples: 20,
      p50_ms: (sortedBurst[9] + sortedBurst[10]) / 2,
      p95_ms: sortedBurst[18] + 0.05 * (sortedBurst[19] - sortedBurst[18]),
      p99_ms: sortedBurst[18] + 0.81 * (sortedBurst[19] - sortedBurst[18]),
      max_ms: 140,
      avg_fps: (1000 * combatBurst.length) / burstSum,
      slowest_one_percent_fps: 1000 / 140,
    }),
  ];
}

function assertClose(actual, expected, label) {
  assert.equal(typeof actual, "number", `${label} must be finite number`);
  assert.ok(Number.isFinite(actual), `${label} must not be NaN/Infinity`);
  const diff = Math.abs(actual - expected);
  assert.ok(
    diff < EPSILON,
    `${label} drift ${diff} exceeded ${EPSILON} (actual=${actual}, expected=${expected})`
  );
}

function assertMonotonicInvariants(summary, name) {
  assert.ok(summary.p50_ms <= summary.p95_ms, `${name}: p50 <= p95`);
  assert.ok(summary.p95_ms <= summary.p99_ms, `${name}: p95 <= p99`);
  assert.ok(summary.p99_ms <= summary.max_ms, `${name}: p99 <= max`);
  assert.ok(
    summary.slowest_one_percent_fps <= summary.avg_fps + 1e-9,
    `${name}: 1%-low (${summary.slowest_one_percent_fps}) <= avg_fps (${summary.avg_fps})`
  );
}

function findPwshBinary() {
  const candidates = ["pwsh", join(homedir(), ".dotnet", "tools", "pwsh")];
  for (const bin of candidates) {
    const probe = spawnSync(bin, ["-NoProfile", "-Command", "$PSVersionTable.PSVersion.ToString()"], {
      encoding: "utf8",
      env: { ...process.env, DOTNET_ROLL_FORWARD: "Major" },
    });
    if (probe.status === 0) {
      return bin;
    }
  }
  return null;
}

function runPowerShellCrossCheck(datasets) {
  const pwsh = findPwshBinary();
  if (!pwsh) {
    return { ran: false, maxDiff: 0 };
  }
  const dir = mkdtempSync(join(tmpdir(), "l185-ruler-"));
  const modulePath = fileURLToPath(new URL("../ClientPerfMetrics.psm1", import.meta.url));
  let maxDiff = 0;
  try {
    const files = datasets.map((ds) => {
      const csvPath = join(dir, `${ds.name}.csv`);
      const lines = ["FrameTime", ...ds.samples.map((v) => String(v))];
      writeFileSync(csvPath, lines.join("\n"), "utf8");
      return { name: ds.name, path: csvPath };
    });
    const script = [
      `Import-Module '${modulePath.replace(/'/g, "''")}' -DisableNameChecking -Force`,
      `$items = '${JSON.stringify(files).replace(/'/g, "''")}' | ConvertFrom-Json`,
      `$out = @{}`,
      `foreach ($it in $items) { $out[$it.name] = Frame-Summary $it.path }`,
      `$out | ConvertTo-Json -Depth 6 -Compress`,
    ].join("; ");
    const res = spawnSync(pwsh, ["-NoProfile", "-Command", script], {
      encoding: "utf8",
      env: { ...process.env, DOTNET_ROLL_FORWARD: "Major" },
    });
    assert.equal(res.status, 0, `pwsh cross-check failed: ${res.stderr}`);
    const psResults = JSON.parse(res.stdout.trim());
    for (const ds of datasets) {
      const nodeVal = summarizeFrameTimes(ds.samples);
      const psVal = psResults[ds.name];
      if (nodeVal === null) {
        assert.equal(psVal, null, `pwsh ${ds.name} must return null`);
        continue;
      }
      for (const field of ["p50_ms", "p95_ms", "p99_ms", "max_ms", "avg_fps", "slowest_one_percent_fps"]) {
        const diff = Math.abs(Number(psVal[field]) - nodeVal[field]);
        maxDiff = Math.max(maxDiff, diff);
        assert.ok(diff < EPSILON, `PS vs Node ${ds.name}.${field} diff=${diff}`);
      }
    }
    return { ran: true, maxDiff };
  } finally {
    rmSync(dir, { recursive: true, force: true });
  }
}

export function runL185MathRuler() {
  const datasets = buildReferenceDatasets();
  for (const ds of datasets) {
    const summary = summarizeFrameTimes(ds.samples);
    if (ds.expected === null) {
      assert.equal(summary, null, `${ds.name} must return null`);
      continue;
    }
    assert.equal(summary.samples, ds.expected.samples, `${ds.name}.samples`);
    assertMonotonicInvariants(summary, ds.name);
    for (const key of ["p50_ms", "p95_ms", "p99_ms", "max_ms", "avg_fps", "slowest_one_percent_fps"]) {
      assertClose(summary[key], ds.expected[key], `${ds.name}.${key}`);
    }
  }
  assert.equal(summarizeFrameTimes([0, -5, Number.NaN, Number.POSITIVE_INFINITY]), null);
  assertClose(orderedFrameRank([10, 20, 30], 0, "NearestRank"), 10, "nearest_rank.zero_clamp");
  assertClose(percentile(datasets[3].samples, 0.99, "NearestRank"), 99, "nearest_rank.linear_p99");

  const spikeAudit = auditPerfMeterCalibration(datasets[4].samples);
  assert.equal(spikeAudit.monotonicity_violated, true, "perf_meter.js spike violation must be flagged");
  assert.ok(spikeAudit.delta_fps > 56, `expected >56 FPS divergence, got ${spikeAudit.delta_fps}`);
  console.warn(
    `[L185-MATH-RULER-AUDIT] read-only perf_meter.js divergence detected on spike_300ms_120: ` +
      `perf_meter 1%-low=${spikeAudit.perf_meter_1pct_low_fps.toFixed(4)} > ` +
      `avg=${spikeAudit.perf_meter_avg_fps.toFixed(4)} ` +
      `(ruler 1%-low=${spikeAudit.ruler_1pct_low_fps.toFixed(6)}, delta=${spikeAudit.delta_fps.toFixed(4)} FPS)`
  );

  const psCheck = runPowerShellCrossCheck(datasets);
  const psNote = psCheck.ran
    ? `pwsh cross-check maxDiff=${psCheck.maxDiff.toExponential(3)}`
    : "pwsh unavailable in sandbox (analytical ruler verified; run bench-client-perf.ps1 -SelfTest on pwsh)";
  console.log(`L185 math ruler: ${datasets.length} reference datasets passed (<1e-6); ${psNote}`);
  return { datasetsCount: datasets.length, spikeAudit, psCheck };
}

if (process.argv[1] && existsSync(process.argv[1])) {
  if (pathToFileURL(process.argv[1]).href === import.meta.url) {
    runL185MathRuler();
  }
}
