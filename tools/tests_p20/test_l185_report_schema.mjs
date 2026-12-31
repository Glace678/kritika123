// 【职责】冻结性能报告 JSON Schema 与数学单调不变量校验器，并内置正负向测试矩阵。
// 【上下游】被 perf_display.mjs 复用校验真实快照与负向拒收，也可独立运行核验离线报告。
// 【不变量】必填字段/类型、_ms/_fps 单位后缀、p50<=p95<=p99<=max 与 1%-low<=avg_fps 严格受控。
// 【复核】node tools/tests_p20/test_l185_report_schema.mjs && node tools/tests_p20/perf_display.mjs。
import assert from "node:assert/strict";
import { pathToFileURL } from "node:url";

const EPS = 1e-9;
const SIGNED_MS_FIELDS = new Set(["clock_offset_change_ms"]);
const FORBIDDEN_UNITLESS_KEYS = new Set([
  "p50", "p95", "p99", "max", "avgFps", "avg_framerate",
  "one_percent_low", "raf_1pct_low", "fps", "median_rtt", "jitter"
]);
const PRESENTMON_CORE_KEYS = [
  "samples", "p50_ms", "p95_ms", "p99_ms", "slowest_one_percent_fps"
];
const HUD_REQUIRED_KEYS = [
  "source", "maximum_retention_seconds", "lifetime_counters",
  "frame_intervals_collected", "raf_fps", "raf_1pct_low_fps",
  "cpu_draw_p50_ms", "dojo_draws", "hud_update_samples",
  "hud_update_p50_ms", "hud_update_p95_ms",
  "accepted_guard_transition_samples", "guard_command_ack_p50_ms",
  "matched_guard_canvas_samples", "guard_ack_state_to_canvas_submit_p50_ms",
  "input_metric_origin", "snapshot_queue_max", "replaced_stale_snapshots",
  "gpu_frame_ms", "gpu_frame_reason", "vram_bytes", "temperature_c",
  "physical_input_to_photon_ms", "net", "authoritative_owner"
];
const NET_REQUIRED_KEYS = [
  "probe_samples", "http_failure_fraction", "unmeasurable_http_replies",
  "median_rtt_ms", "interarrival_jitter_ms", "clock_offset_change_ms",
  "clock_rate_estimate_ppm", "wire_packet_loss", "scope"
];

function fail(path, detail) {
  throw new Error(`Schema violation at ${path}: ${detail}`);
}

function isPlainObject(value) {
  return value !== null && typeof value === "object" && !Array.isArray(value);
}

function requireObject(value, path) {
  if (!isPlainObject(value)) {
    fail(path, "expected plain object");
  }
}

function requireKeys(obj, keys, path) {
  for (const key of keys) {
    if (!Object.prototype.hasOwnProperty.call(obj, key) || obj[key] === undefined) {
      fail(`${path}.${key}`, "missing required field");
    }
  }
}

function requireNonNegInt(value, path) {
  if (!Number.isInteger(value) || value < 0) {
    fail(path, `expected non-negative integer, got ${JSON.stringify(value)}`);
  }
}

function requirePosInt(value, path) {
  if (!Number.isInteger(value) || value < 1) {
    fail(path, `expected positive integer, got ${JSON.stringify(value)}`);
  }
}

function requireString(value, path, nonEmpty = true) {
  if (typeof value !== "string" || (nonEmpty && value.length === 0)) {
    fail(path, `expected ${nonEmpty ? "non-empty " : ""}string`);
  }
}

function requireNumber(value, path, { positive = false, signed = false, nullable = false } = {}) {
  if (value === null) {
    if (!nullable) {
      fail(path, "unexpected null");
    }
    return;
  }
  if (typeof value !== "number" || !Number.isFinite(value)) {
    fail(path, `expected finite number, got ${JSON.stringify(value)}`);
  }
  if (positive && value <= 0) {
    fail(path, `expected > 0, got ${value}`);
  }
  if (!signed && value < 0) {
    fail(path, `expected >= 0, got ${value}`);
  }
}

function requireFraction(value, path, nullable = false) {
  requireNumber(value, path, { nullable });
  if (value !== null && value > 1 + EPS) {
    fail(path, `expected fraction in [0, 1], got ${value}`);
  }
}

function checkUnitSuffixContract(obj, path) {
  for (const [key, value] of Object.entries(obj)) {
    if (FORBIDDEN_UNITLESS_KEYS.has(key)) {
      fail(`${path}.${key}`, "unit suffix contract requires _ms or _fps suffix");
    }
    if (key.endsWith("_ms") && !Array.isArray(value)) {
      requireNumber(value, `${path}.${key}`, {
        nullable: true,
        signed: SIGNED_MS_FIELDS.has(key)
      });
    } else if (key.endsWith("_fps")) {
      requireNumber(value, `${path}.${key}`, { positive: true, nullable: true });
    }
  }
}

function assertMonotonicQuantiles(obj, keys, path) {
  const present = keys.filter(k => typeof obj[k] === "number");
  for (let i = 1; i < present.length; i++) {
    const prev = present[i - 1], curr = present[i];
    if (obj[prev] > obj[curr] + EPS) {
      fail(`${path}.${prev}`, `monotonic violation: ${prev} (${obj[prev]}) > ${curr} (${obj[curr]})`);
    }
  }
}

function assertLowNotAboveAvg(low, avg, lowPath, avgName) {
  if (typeof low === "number" && typeof avg === "number" && low > avg + EPS) {
    fail(lowPath, `monotonic violation: ${low} > ${avgName} (${avg})`);
  }
}

export function validatePresentMonSummary(report, options = {}) {
  requireObject(report, "presentmon");
  requireKeys(report, PRESENTMON_CORE_KEYS, "presentmon");
  if (report.schema_version !== undefined) {
    if (typeof report.schema_version !== "string" && !Number.isInteger(report.schema_version)) {
      fail("presentmon.schema_version", "expected string or integer");
    }
  }
  const needExtended = options.requireExtended === true || report.schema_version !== undefined;
  if (needExtended) {
    requireKeys(report, ["max_ms", "avg_fps"], "presentmon");
  }
  checkUnitSuffixContract(report, "presentmon");
  requireNonNegInt(report.samples, "presentmon.samples");
  if (report.observed_swapchains !== undefined) {
    requireNonNegInt(report.observed_swapchains, "presentmon.observed_swapchains");
  }
  const metricKeys = [
    "p50_ms", "p95_ms", "p99_ms", "max_ms",
    "slowest_one_percent_fps", "slowest_point_one_percent_fps", "avg_fps"
  ];
  if (report.samples === 0) {
    for (const key of metricKeys) {
      if (report[key] !== undefined && report[key] !== null) {
        fail(`presentmon.${key}`, `expected null when samples === 0, got ${JSON.stringify(report[key])}`);
      }
    }
    return true;
  }
  for (const key of ["p50_ms", "p95_ms", "p99_ms", "slowest_one_percent_fps"]) {
    requireNumber(report[key], `presentmon.${key}`, { positive: true });
  }
  if (report.max_ms !== undefined) {
    requireNumber(report.max_ms, "presentmon.max_ms", { positive: true });
  }
  if (report.avg_fps !== undefined) {
    requireNumber(report.avg_fps, "presentmon.avg_fps", { positive: true });
  }
  if (report.slowest_point_one_percent_fps !== undefined) {
    requireNumber(report.slowest_point_one_percent_fps, "presentmon.slowest_point_one_percent_fps", {
      positive: true, nullable: true
    });
  }
  assertMonotonicQuantiles(report, ["p50_ms", "p95_ms", "p99_ms", "max_ms"], "presentmon");
  assertLowNotAboveAvg(report.slowest_one_percent_fps, report.avg_fps,
    "presentmon.slowest_one_percent_fps", "avg_fps");
  assertLowNotAboveAvg(report.slowest_point_one_percent_fps, report.slowest_one_percent_fps,
    "presentmon.slowest_point_one_percent_fps", "slowest_one_percent_fps");
  return true;
}

function validateNet(net) {
  requireObject(net, "hud.net");
  requireKeys(net, NET_REQUIRED_KEYS, "hud.net");
  checkUnitSuffixContract(net, "hud.net");
  requireNonNegInt(net.probe_samples, "hud.net.probe_samples");
  requireNonNegInt(net.unmeasurable_http_replies, "hud.net.unmeasurable_http_replies");
  if (net.unmeasurable_http_replies > net.probe_samples) {
    fail("hud.net.unmeasurable_http_replies", "exceeds probe_samples");
  }
  if (net.probe_samples === 0 && net.http_failure_fraction !== null) {
    fail("hud.net.http_failure_fraction", "expected null when probe_samples === 0");
  }
  requireFraction(net.http_failure_fraction, "hud.net.http_failure_fraction", net.probe_samples === 0);
  requireNumber(net.median_rtt_ms, "hud.net.median_rtt_ms", { nullable: true });
  requireNumber(net.interarrival_jitter_ms, "hud.net.interarrival_jitter_ms", { nullable: true });
  requireNumber(net.clock_offset_change_ms, "hud.net.clock_offset_change_ms", { signed: true, nullable: true });
  requireNumber(net.clock_rate_estimate_ppm, "hud.net.clock_rate_estimate_ppm", { signed: true, nullable: true });
  requireFraction(net.wire_packet_loss, "hud.net.wire_packet_loss", true);
  requireString(net.scope, "hud.net.scope");
}

function validateAuthoritativeOwner(owner, path = "hud.authoritative_owner") {
  if (owner === null) {
    return;
  }
  requireObject(owner, path);
  checkUnitSuffixContract(owner, path);
  for (const intKey of ["samples", "window", "lesson"]) {
    if (owner[intKey] !== undefined) {
      requireNonNegInt(owner[intKey], `${path}.${intKey}`);
    }
  }
  if (owner.source !== undefined) {
    requireString(owner.source, `${path}.source`);
  }
  assertMonotonicQuantiles(owner, ["p50_ms", "p95_ms", "p99_ms", "max_ms"], path);
  assertMonotonicQuantiles(owner, ["p50_work_ms", "p95_work_ms", "p99_work_ms", "max_work_ms"], path);
  assertLowNotAboveAvg(owner.slowest_one_percent_fps, owner.avg_fps,
    `${path}.slowest_one_percent_fps`, "avg_fps");
  assertLowNotAboveAvg(owner.raf_1pct_low_fps, owner.raf_fps,
    `${path}.raf_1pct_low_fps`, "raf_fps");
  if (owner.last !== undefined && owner.last !== null) {
    validateAuthoritativeOwner(owner.last, `${path}.last`);
  }
}

function validateSnapshotExtras(snapshot) {
  if (snapshot.observed_seconds !== undefined) {
    if (!Array.isArray(snapshot.observed_seconds)) {
      fail("hud.observed_seconds", "expected array");
    }
    for (let i = 0; i < snapshot.observed_seconds.length; i++) {
      const row = snapshot.observed_seconds[i], p = `hud.observed_seconds[${i}]`;
      requireObject(row, p);
      requireKeys(row, ["relative_second", "raf_intervals", "dojo_draws", "mean_raf_interval_ms", "mean_draw_cpu_ms"], p);
      if (!Number.isInteger(row.relative_second) || row.relative_second > 0) {
        fail(`${p}.relative_second`, "expected integer <= 0");
      }
      requireNonNegInt(row.raf_intervals, `${p}.raf_intervals`);
      requireNonNegInt(row.dojo_draws, `${p}.dojo_draws`);
      requireNumber(row.mean_raf_interval_ms, `${p}.mean_raf_interval_ms`, {
        positive: row.raf_intervals > 0, nullable: row.raf_intervals === 0
      });
      requireNumber(row.mean_draw_cpu_ms, `${p}.mean_draw_cpu_ms`, { nullable: row.dojo_draws === 0 });
    }
  }
  if (snapshot.hud_update_durations_ms !== undefined) {
    if (!Array.isArray(snapshot.hud_update_durations_ms)) {
      fail("hud.hud_update_durations_ms", "expected array");
    }
    if (snapshot.hud_update_durations_ms.length !== snapshot.hud_update_samples) {
      fail("hud.hud_update_durations_ms", "length must match hud_update_samples");
    }
    for (let i = 0; i < snapshot.hud_update_durations_ms.length; i++) {
      requireNumber(snapshot.hud_update_durations_ms[i], `hud.hud_update_durations_ms[${i}]`);
    }
  }
  if (snapshot.clock !== undefined) {
    requireObject(snapshot.clock, "hud.clock");
    requireKeys(snapshot.clock, ["cross_origin_isolated", "smallest_observed_positive_step_ms"], "hud.clock");
    if (typeof snapshot.clock.cross_origin_isolated !== "boolean") {
      fail("hud.clock.cross_origin_isolated", "expected boolean");
    }
    requireNumber(snapshot.clock.smallest_observed_positive_step_ms,
      "hud.clock.smallest_observed_positive_step_ms", { positive: true, nullable: true });
  }
}

function validateHudCountsAndMetrics(snapshot, strictInvariants) {
  requireNonNegInt(snapshot.frame_intervals_collected, "hud.frame_intervals_collected");
  requireNonNegInt(snapshot.dojo_draws, "hud.dojo_draws");
  requireNonNegInt(snapshot.hud_update_samples, "hud.hud_update_samples");
  requireNonNegInt(snapshot.accepted_guard_transition_samples, "hud.accepted_guard_transition_samples");
  requireNonNegInt(snapshot.matched_guard_canvas_samples, "hud.matched_guard_canvas_samples");
  requirePosInt(snapshot.snapshot_queue_max, "hud.snapshot_queue_max");
  requireNonNegInt(snapshot.replaced_stale_snapshots, "hud.replaced_stale_snapshots");
  const hasFrames = snapshot.frame_intervals_collected > 0;
  requireNumber(snapshot.raf_fps, "hud.raf_fps", { positive: hasFrames, nullable: !hasFrames });
  requireNumber(snapshot.raf_1pct_low_fps, "hud.raf_1pct_low_fps", { positive: hasFrames, nullable: !hasFrames });
  if (!hasFrames && (snapshot.raf_fps !== null || snapshot.raf_1pct_low_fps !== null)) {
    fail("hud.raf_fps", "expected null raf metrics when frame_intervals_collected === 0");
  }
  if (strictInvariants && hasFrames) {
    assertLowNotAboveAvg(snapshot.raf_1pct_low_fps, snapshot.raf_fps, "hud.raf_1pct_low_fps", "raf_fps");
  }
  const hasHud = snapshot.hud_update_samples > 0;
  requireNumber(snapshot.hud_update_p50_ms, "hud.hud_update_p50_ms", { nullable: !hasHud });
  requireNumber(snapshot.hud_update_p95_ms, "hud.hud_update_p95_ms", { nullable: !hasHud });
  if (!hasHud && (snapshot.hud_update_p50_ms !== null || snapshot.hud_update_p95_ms !== null)) {
    fail("hud.hud_update_p50_ms", "expected null hud quantiles when hud_update_samples === 0");
  }
  assertMonotonicQuantiles(snapshot, ["hud_update_p50_ms", "hud_update_p95_ms"], "hud");
  requireNumber(snapshot.cpu_draw_p50_ms, "hud.cpu_draw_p50_ms", { nullable: true });
  requireNumber(snapshot.guard_command_ack_p50_ms, "hud.guard_command_ack_p50_ms", {
    nullable: snapshot.accepted_guard_transition_samples === 0
  });
  requireNumber(snapshot.guard_ack_state_to_canvas_submit_p50_ms, "hud.guard_ack_state_to_canvas_submit_p50_ms", {
    nullable: snapshot.matched_guard_canvas_samples === 0
  });
}

export function validateHudSnapshot(snapshot, options = {}) {
  requireObject(snapshot, "hud");
  requireKeys(snapshot, HUD_REQUIRED_KEYS, "hud");
  if (options.requireSnapshotFields === true) {
    requireKeys(snapshot, ["observed_seconds", "hud_update_durations_ms", "clock"], "hud");
  }
  checkUnitSuffixContract(snapshot, "hud");
  requireString(snapshot.source, "hud.source");
  requirePosInt(snapshot.maximum_retention_seconds, "hud.maximum_retention_seconds");
  if (!Array.isArray(snapshot.lifetime_counters) || snapshot.lifetime_counters.some(c => typeof c !== "string" || !c)) {
    fail("hud.lifetime_counters", "expected array of non-empty strings");
  }
  requireString(snapshot.input_metric_origin, "hud.input_metric_origin");
  requireString(snapshot.gpu_frame_reason, "hud.gpu_frame_reason");
  requireNumber(snapshot.gpu_frame_ms, "hud.gpu_frame_ms", { nullable: true });
  requireNumber(snapshot.vram_bytes, "hud.vram_bytes", { nullable: true });
  requireNumber(snapshot.temperature_c, "hud.temperature_c", { signed: true, nullable: true });
  requireNumber(snapshot.physical_input_to_photon_ms, "hud.physical_input_to_photon_ms", { nullable: true });
  validateHudCountsAndMetrics(snapshot, options.strictInvariants === true);
  validateNet(snapshot.net);
  validateAuthoritativeOwner(snapshot.authoritative_owner);
  validateSnapshotExtras(snapshot);
  return true;
}

export function summarizeFrameTimesMs(rawSamples) {
  const valid = rawSamples.filter(v => typeof v === "number" && Number.isFinite(v) && v > 0).sort((a, b) => a - b);
  const count = valid.length;
  if (count === 0) {
    return {
      schema_version: "l185.presentmon.v1", samples: 0,
      p50_ms: null, p95_ms: null, p99_ms: null, max_ms: null,
      avg_fps: null, slowest_one_percent_fps: null
    };
  }
  const rank = q => valid[Math.max(0, Math.ceil(count * q) - 1)];
  const total = valid.reduce((acc, v) => acc + v, 0);
  const slowCount = Math.max(1, Math.ceil(count * 0.01));
  let slowSum = 0;
  for (let i = count - slowCount; i < count; i++) {
    slowSum += valid[i];
  }
  return {
    schema_version: "l185.presentmon.v1", samples: count,
    p50_ms: rank(0.5), p95_ms: rank(0.95), p99_ms: rank(0.99), max_ms: valid[count - 1],
    avg_fps: (1000 * count) / total, slowest_one_percent_fps: (1000 * slowCount) / slowSum
  };
}

function sampleHudBase() {
  return {
    source: "independent local practice telemetry", maximum_retention_seconds: 60,
    lifetime_counters: ["dojo_draws", "replaced_stale_snapshots"],
    frame_intervals_collected: 10, raf_fps: 60, raf_1pct_low_fps: 45,
    cpu_draw_p50_ms: 1.2, dojo_draws: 10, hud_update_samples: 2,
    hud_update_p50_ms: 0.2, hud_update_p95_ms: 0.4,
    accepted_guard_transition_samples: 1, guard_command_ack_p50_ms: 5,
    matched_guard_canvas_samples: 1, guard_ack_state_to_canvas_submit_p50_ms: 12,
    input_metric_origin: "local accepted guard action dispatch until matching guard state painted to Canvas2D; not photons",
    snapshot_queue_max: 1, replaced_stale_snapshots: 0,
    gpu_frame_ms: null, gpu_frame_reason: "Canvas2D does not expose timing for this scene",
    vram_bytes: null, temperature_c: null, physical_input_to_photon_ms: null,
    net: {
      probe_samples: 2, http_failure_fraction: 0, unmeasurable_http_replies: 0,
      median_rtt_ms: 4.5, interarrival_jitter_ms: 0.3, clock_offset_change_ms: -0.1,
      clock_rate_estimate_ppm: 12, wire_packet_loss: null,
      scope: "same-origin loopback HTTP; no wire loss inference"
    },
    authoritative_owner: { samples: 10, p50_ms: 1.0, p95_ms: 2.0, p99_ms: 3.0, avg_fps: 60, slowest_one_percent_fps: 50 }
  };
}

export function verifyMalformedReportRejection() {
  const goodPm = summarizeFrameTimesMs([16, 16, 17, 18, 300]);
  assert.equal(validatePresentMonSummary(goodPm), true);
  assert.equal(validatePresentMonSummary({ ...goodPm, p50_ms: goodPm.p95_ms + 1e-10 }), true);
  const badPresentMonCases = [
    ["missing required field", () => { const c = { ...goodPm }; delete c.p95_ms; return c; }],
    ["missing extended field with schema_version", () => { const c = { ...goodPm }; delete c.max_ms; return c; }],
    ["negative sample count", () => ({ ...goodPm, samples: -1 })],
    ["non-integer sample count", () => ({ ...goodPm, samples: 1.5 })],
    ["negative p50_ms", () => ({ ...goodPm, p50_ms: -2 })],
    ["NaN p95_ms", () => ({ ...goodPm, p95_ms: Number.NaN })],
    ["Infinity max_ms", () => ({ ...goodPm, max_ms: Number.POSITIVE_INFINITY })],
    ["string fps", () => ({ ...goodPm, avg_fps: "60" })],
    ["unit suffix violation", () => ({ ...goodPm, p50: 16 })],
    ["inverted p50 > p95", () => ({ ...goodPm, p50_ms: 25, p95_ms: 18 })],
    ["inverted p95 > p99", () => ({ ...goodPm, p95_ms: 350, p99_ms: 300 })],
    ["inverted p99 > max", () => ({ ...goodPm, p99_ms: 301, max_ms: 300 })],
    ["1%-low > avg_fps", () => ({ ...goodPm, slowest_one_percent_fps: goodPm.avg_fps + 1 })],
    ["empty samples with non-null metric", () => ({ ...summarizeFrameTimesMs([]), p50_ms: 16 })]
  ];
  for (const [label, build] of badPresentMonCases) {
    assert.throws(() => validatePresentMonSummary(build()), /Schema violation/, `PresentMon must reject: ${label}`);
  }
  const goodHud = sampleHudBase();
  assert.equal(validateHudSnapshot(goodHud, { strictInvariants: true }), true);
  const badHudCases = [
    ["missing net object", () => { const c = { ...goodHud }; delete c.net; return c; }],
    ["tampered owner negative samples", () => ({ ...goodHud, authoritative_owner: { samples: -5 } })],
    ["tampered owner string fps", () => ({ ...goodHud, authoritative_owner: { samples: 5, avg_fps: "60" } })],
    ["tampered owner inverted quantiles", () => ({ ...goodHud, authoritative_owner: { samples: 5, p50_ms: 20, p95_ms: 10 } })],
    ["tampered owner 1%-low > avg_fps", () => ({ ...goodHud, authoritative_owner: { samples: 5, avg_fps: 60, slowest_one_percent_fps: 75 } })],
    ["inverted hud p50 > p95", () => ({ ...goodHud, hud_update_p50_ms: 1.5, hud_update_p95_ms: 0.4 })],
    ["strict hud raf_1pct_low_fps > raf_fps", () => ({ ...goodHud, raf_fps: 60, raf_1pct_low_fps: 65 })],
    ["hud unit suffix violation", () => ({ ...goodHud, fps: 60 })]
  ];
  for (const [label, build] of badHudCases) {
    assert.throws(() => validateHudSnapshot(build(), { strictInvariants: true }), /Schema violation/, `HUD must reject: ${label}`);
  }
}

async function runSelfTest() {
  const spikeSeries = Array.from({ length: 99 }, () => 16).concat([300]);
  const unsorted = [300, 16, 22, 14, 18, 16, 40, 15, 16, 17];
  const positiveCases = [
    ["empty sequence", summarizeFrameTimesMs([])],
    ["single frame", summarizeFrameTimesMs([16.667])],
    ["identical frames", summarizeFrameTimesMs(Array.from({ length: 120 }, () => 16.667))],
    ["300ms spike", summarizeFrameTimesMs(spikeSeries)],
    ["unsorted array", summarizeFrameTimesMs(unsorted)],
    ["legacy ClientPerfMetrics summary", {
      samples: 1000, observed_swapchains: 2, p50_ms: 500, p95_ms: 950, p99_ms: 990,
      slowest_one_percent_fps: 1.0, slowest_point_one_percent_fps: 1.0
    }]
  ];
  for (const [label, summary] of positiveCases) {
    assert.equal(validatePresentMonSummary(summary), true, `valid PresentMon failed: ${label}`);
  }
  const { Meter } = await import("../../model_viewer_upgrade/p18_sparring/perf_meter.js");
  const meter = new Meter();
  assert.equal(validateHudSnapshot(meter.current()), true);
  assert.equal(validateHudSnapshot(meter.snapshot(performance.now()), { requireSnapshotFields: true }), true);
  for (let i = 0; i < 12; i++) {
    meter.frame(1000 + i * 16);
    meter.draw(1000 + i * 16, 0.8, { perf_owner: { samples: i + 1, last_work_ms: 0.4 } });
    meter.hud.push(0.15 + (i % 3) * 0.05, 1000 + i * 16);
  }
  assert.equal(validateHudSnapshot(meter.current(), { strictInvariants: true }), true);
  assert.equal(validateHudSnapshot(meter.snapshot(1200), { requireSnapshotFields: true, strictInvariants: true }), true);
  verifyMalformedReportRejection();
  console.log("l185 report schema & monotonic invariant matrix: all positive and negative cases pass");
}

if (process.argv[1] && import.meta.url === pathToFileURL(process.argv[1]).href) {
  await runSelfTest();
}
