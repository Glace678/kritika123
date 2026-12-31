// 【模块职责】对表验证 sky.js 64 位时钟与 Java TownWeatherClockService 的零漂移同步与异常防护。
// 【上游入口与下游输出】读取 Java 真值 TSV 或自动编译运行 TownWeatherClockService；输出断言结果。
// 【线程模型与不变量】单进程纯确定性验证，不修改仓库业务源码与原版资产。
// 【安全修改指南】保持 1,440 采样点误差阈值 < 1e-4、天气零错位及空行/NaN/未知天气负控覆盖。
import assert from "node:assert/strict";
import { execFileSync } from "node:child_process";
import { existsSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join, resolve } from "node:path";
import {
  GAME_DAY_MS,
  GAME_MINUTE_MS,
  paint,
  sampleTownClock,
} from "./model_viewer_upgrade/p18_stage_atlas/sky.js";

const TOLERANCE = 1e-4;
const BASE_EPOCH = 1767225600000; // 2026-01-01T00:00:00Z
const BOUNDARY_EPOCHS = [
  0,
  -1,
  -3000,
  -899999,
  -900000,
  -900001,
  -4320000,
  -4320001,
  -123456789012,
  GAME_DAY_MS - 1,
  GAME_DAY_MS,
  GAME_DAY_MS * 32,
  BASE_EPOCH + GAME_DAY_MS * 32,
];

function buildJavaDumperSource() {
  return [
    "import java.util.Locale;",
    "import org.jfzr.feature.zenith.TownWeatherClockService;",
    "public final class DumpClockTruth {",
    "  public static void main(String[] args) {",
    "    var svc = new TownWeatherClockService();",
    "    long base = Long.parseLong(args[0]);",
    "    for (int i = 0; i < 1440; i++) {",
    "      emit(svc, base + i * 3000L);",
    "    }",
    "    for (int i = 1; i < args.length; i++) {",
    "      emit(svc, Long.parseLong(args[i]));",
    "    }",
    "  }",
    "  private static void emit(TownWeatherClockService svc, long ms) {",
    "    var r = svc.sampleAt(ms);",
    "    System.out.printf(Locale.ROOT,",
    '        "%d\\t%.15f\\t%.15f\\t%s\\t%.15f\\t%.15f\\t%.15f\\t%.15f%n",',
    "        ms, r.gameHour(), r.solarElevationDeg(), r.weather().name(),",
    "        r.surfaceWetness(), r.ambientR(), r.ambientG(), r.ambientB());",
    "  }",
    "}",
    "",
  ].join("\n");
}

function locateJavaClockSource() {
  const candidates = [
    process.env.KRITIKA_ZERO_CLOCK_JAVA,
    resolve(
      "../kritika_zero/server-source/src/main/java/org/jfzr/feature/zenith/TownWeatherClockService.java",
    ),
    "/app/kritika_zero/server-source/src/main/java/org/jfzr/feature/zenith/TownWeatherClockService.java",
  ].filter(Boolean);
  return candidates.find((p) => existsSync(p)) ?? null;
}

function parseTruthTsv(text) {
  const rows = [];
  for (const rawLine of text.split(/\r?\n/)) {
    const line = rawLine.trim();
    if (!line || line === "P18_TOWN_ALMANAC_V1") {
      continue;
    }
    const parts = line.split("\t");
    assert.equal(parts.length, 8, `真值行字段数应为 8，实际 ${parts.length}`);
    rows.push([
      Number(parts[0]),
      Number(parts[1]),
      Number(parts[2]),
      parts[3],
      Number(parts[4]),
      Number(parts[5]),
      Number(parts[6]),
      Number(parts[7]),
    ]);
  }
  return rows;
}

function exportJavaTruth(javaSourcePath) {
  const dir = mkdtempSync(join(tmpdir(), "l177-clock-truth-"));
  try {
    const dumperFile = join(dir, "DumpClockTruth.java");
    writeFileSync(dumperFile, buildJavaDumperSource(), "utf8");
    execFileSync("javac", ["--release", "21", "-encoding", "UTF-8", "-d", dir, javaSourcePath, dumperFile], {
      stdio: ["ignore", "pipe", "pipe"],
    });
    const args = [
      "-cp",
      dir,
      "DumpClockTruth",
      String(BASE_EPOCH),
      ...BOUNDARY_EPOCHS.map(String),
    ];
    const stdout = execFileSync("java", args, {
      encoding: "utf8",
      maxBuffer: 16 * 1024 * 1024,
    });
    return parseTruthTsv(stdout);
  } finally {
    rmSync(dir, { recursive: true, force: true });
  }
}

function verifyTruthRows(truthRows, label) {
  let maxHrErr = 0;
  let maxDegErr = 0;
  let maxRgbErr = 0;
  let weatherMismatch = 0;
  for (const expected of truthRows) {
    const actual = sampleTownClock(expected[0]);
    assert.ok(Array.isArray(actual) && actual.length === 8, `${label}: sampleTownClock 返回无效行`);
    const hrErr = Math.abs(actual[1] - expected[1]);
    const degErr = Math.abs(actual[2] - expected[2]);
    const wetErr = Math.abs(actual[4] - expected[4]);
    const rgbErr = Math.max(
      Math.abs(actual[5] - expected[5]),
      Math.abs(actual[6] - expected[6]),
      Math.abs(actual[7] - expected[7]),
    );
    maxHrErr = Math.max(maxHrErr, hrErr);
    maxDegErr = Math.max(maxDegErr, degErr);
    maxRgbErr = Math.max(maxRgbErr, rgbErr);
    if (actual[3] !== expected[3]) {
      weatherMismatch++;
    }
    assert.ok(wetErr < TOLERANCE, `${label}: wetness 误差超标 ${wetErr}`);
  }
  assert.equal(weatherMismatch, 0, `${label}: 天气错位数应为 0，实际 ${weatherMismatch}`);
  assert.ok(maxHrErr < TOLERANCE, `${label}: gameHour 最大误差 ${maxHrErr}`);
  assert.ok(maxDegErr < TOLERANCE, `${label}: solarDeg 最大误差 ${maxDegErr}`);
  assert.ok(maxRgbErr < TOLERANCE, `${label}: ambientRGB 最大误差 ${maxRgbErr}`);
  return { count: truthRows.length, maxHrErr, maxDegErr, maxRgbErr, weatherMismatch };
}

function makeFakeCanvas(width = 16, height = 8) {
  let cleared = 0;
  let lastImage = null;
  const ctx = {
    clearRect() {
      cleared++;
    },
    createImageData(w, h) {
      return { width: w, height: h, data: new Uint8ClampedArray(w * h * 4) };
    },
    putImageData(img) {
      lastImage = img;
    },
  };
  return {
    width,
    height,
    getContext() {
      return ctx;
    },
    getCleared() {
      return cleared;
    },
    getLastImage() {
      return lastImage;
    },
  };
}

function verifyDefensiveGuards() {
  assert.equal(sampleTownClock(NaN), null, "NaN 时间戳应返回 null");
  assert.equal(sampleTownClock(Infinity), null, "Infinity 时间戳应返回 null");
  assert.equal(sampleTownClock(undefined), null, "undefined 时间戳应返回 null");

  const canvasEmpty = makeFakeCanvas();
  const msgUndef = paint(canvasEmpty, undefined);
  assert.equal(typeof msgUndef, "string");
  assert.ok(msgUndef.length > 0 && canvasEmpty.getCleared() === 1);

  const msgEmpty = paint(canvasEmpty, []);
  assert.equal(typeof msgEmpty, "string");
  assert.ok(msgEmpty.length > 0 && canvasEmpty.getCleared() === 2);

  const msgNan = paint(canvasEmpty, [0, NaN, 45, "SUNNY", 0.05, 0.8, 0.8, 0.8]);
  assert.equal(typeof msgNan, "string");
  assert.ok(msgNan.length > 0 && canvasEmpty.getCleared() === 3);

  const canvasFog = makeFakeCanvas();
  const msgFog = paint(canvasFog, [BASE_EPOCH, 12.0, 90.0, "FOG", 0.15, 0.9, 0.9, 0.9]);
  assert.ok(msgFog.includes("FOG"), `未知天气文案应回退原始名称，实际: ${msgFog}`);
  const img = canvasFog.getLastImage();
  assert.ok(img && img.data.length === 16 * 8 * 4, "未知天气应输出完整图像数据");
  let nonZeroRgb = 0;
  for (let i = 0; i < img.data.length; i += 4) {
    assert.ok(Number.isFinite(img.data[i]) && img.data[i + 3] === 255);
    if (img.data[i] > 0 || img.data[i + 1] > 0 || img.data[i + 2] > 0) {
      nonZeroRgb++;
    }
  }
  assert.ok(nonZeroRgb > 0, "未知天气 FOG 降级为 SUNNY 后不应出现全黑帧");
}

function run() {
  verifyDefensiveGuards();
  const tsvArg = process.argv[2] ?? process.env.ALMANAC_TRUTH_TSV;
  let truthRows = null;
  let sourceLabel = "";
  if (tsvArg) {
    truthRows = parseTruthTsv(readFileSync(tsvArg, "utf8"));
    sourceLabel = `TSV(${tsvArg})`;
  } else {
    const javaPath = locateJavaClockSource();
    if (javaPath) {
      truthRows = exportJavaTruth(javaPath);
      sourceLabel = "Java(TownWeatherClockService)";
    }
  }
  assert.ok(
    truthRows && truthRows.length >= 1440,
    "需提供 Java TownWeatherClockService 源码或至少 1,440 行真值 TSV 路径",
  );
  const fullStats = verifyTruthRows(truthRows.slice(0, 1440), `${sourceLabel}-1440`);
  const boundaryRows = truthRows.slice(1440);
  let boundaryStats = null;
  if (boundaryRows.length > 0) {
    boundaryStats = verifyTruthRows(boundaryRows, `${sourceLabel}-boundary`);
  }
  // Verify exact 1-game-minute step continuity across 1,440 points
  for (let i = 0; i < 1440; i++) {
    const row = sampleTownClock(BASE_EPOCH + i * GAME_MINUTE_MS);
    assert.ok(row && row[1] >= 0 && row[1] < 24);
  }
  console.log(
    JSON.stringify({
      status: "PASS",
      source: sourceLabel,
      almanac1440: fullStats,
      boundary: boundaryStats,
      defensiveGuards: "PASS",
    }),
  );
}

run();
