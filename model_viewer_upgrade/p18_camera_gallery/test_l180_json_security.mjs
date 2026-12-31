// 【模块职责】验证 gallery.js 的零依赖 JSON 反序列化安全防线、白名单校验与基线渲染回归。
// 【上游入口与下游输出】读取同目录 gallery.js 在隔离 VM 沙箱执行，输出断言结果与退出码。
// 【线程模型与不变量】纯离线单进程串行执行，不发网络请求，不修改仓库文件。
// 【安全修改指南】新增对抗样本或字段校验时须同步更新本测试，保持 100% 拦截率与零回归。
import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";
import vm from "node:vm";

const DIR = path.dirname(fileURLToPath(import.meta.url));
const GALLERY_JS_PATH = path.join(DIR, "gallery.js");
const GALLERY_SOURCE = fs.readFileSync(GALLERY_JS_PATH, "utf8");

function createMockCtx() {
  const ops = [];
  const ctx = {
    ops,
    fillStyle: "",
    strokeStyle: "",
    lineWidth: 1,
    textAlign: "start",
    font: "",
    createLinearGradient: (x0, y0, x1, y1) => {
      const stops = [];
      ops.push(["createLinearGradient", x0, y0, x1, y1]);
      return { addColorStop: (o, c) => stops.push([o, c]) };
    },
    fillRect: (...a) => ops.push(["fillRect", ...a]),
    strokeRect: (...a) => ops.push(["strokeRect", ...a]),
    beginPath: () => ops.push(["beginPath"]),
    moveTo: (x, y) => ops.push(["moveTo", x, y]),
    lineTo: (x, y) => ops.push(["lineTo", x, y]),
    closePath: () => ops.push(["closePath"]),
    fill: () => ops.push(["fill", ctx.fillStyle]),
    stroke: () => ops.push(["stroke", ctx.strokeStyle]),
    setLineDash: (d) => ops.push(["setLineDash", d.slice()]),
    arc: (...a) => ops.push(["arc", ...a]),
    fillText: (t, x, y) => ops.push(["fillText", t, x, y]),
  };
  return ctx;
}

function makeElement(tag, id, extra = {}) {
  const listeners = new Map();
  return {
    tagName: tag.toUpperCase(),
    id,
    value: "",
    min: "",
    max: "",
    checked: false,
    disabled: false,
    textContent: "",
    dataset: {},
    addEventListener(type, fn) {
      if (!listeners.has(type)) {
        listeners.set(type, []);
      }
      listeners.get(type).push(fn);
    },
    dispatch(type) {
      for (const fn of listeners.get(type) || []) {
        fn();
      }
    },
    ...extra,
  };
}

function createMockDom(rawJson) {
  const ctx = createMockCtx();
  const options = [
    makeElement("option", "", { value: "0", textContent: "开阔展台" }),
    makeElement("option", "", { value: "1", textContent: "带隔墙的回廊" }),
  ];
  const room = makeElement("select", "room", {
    value: "0",
    options,
    remove(idx) {
      options.splice(idx, 1);
    },
    appendChild(opt) {
      options.push(opt);
    },
  });
  const frame = makeElement("input", "frame", { min: "0", max: "143", value: "0" });
  const labels = makeElement("input", "labels", { checked: false });
  const status = makeElement("output", "status");
  const stage = makeElement("canvas", "stage", { getContext: () => ctx });
  const jsonEl = makeElement("script", "frames-json", { textContent: rawJson });
  const byId = { room, frame, labels, status, stage, "frames-json": jsonEl };
  const document = {
    getElementById: (id) => byId[id] || null,
    querySelector: (sel) => (sel === "#frames-json" ? jsonEl : null),
    createElement: (tag) => makeElement(tag, ""),
  };
  return { document, byId, ctx };
}

function runGallery(rawJson) {
  const env = createMockDom(rawJson);
  const sandbox = { document: env.document, Math, Number, String, Array, Object, Set, JSON };
  const context = vm.createContext(sandbox);
  vm.runInContext(GALLERY_SOURCE, context, { filename: "gallery.js" });
  const polluted = vm.runInContext("({}).polluted", context);
  const galleryRef = vm.runInContext("typeof gallery !== 'undefined' ? gallery : null", context);
  return { ...env, polluted, galleryRef };
}

function makeValidFrame(i, status = 1) {
  if (status !== 1) {
    return { i, status };
  }
  const labels = Array.from({ length: 64 }, (_, k) => [40 + (k % 8) * 100, 40 + Math.floor(k / 8) * 50, 1]);
  return {
    i,
    status: 1,
    eye: [0, 2, -6],
    pivot: [0, 1.2, 0],
    forward: [0, 0, 1],
    p: [0.35, 0.5],
    s: [0.65, 0.5],
    world_p: [-1, 1, 0],
    world_s: [1, 1, 0],
    fov: 1.0,
    arm: 4.25,
    wanted: 4.5,
    flags: 8,
    casts: 16,
    tests: 32,
    whiskers: Array.from({ length: 16 }, () => 3.5),
    hud: { code: 1, ns: 9000, quads: 128, labels },
  };
}

function makeValidGallery(roomCount = 2, frameCount = 144) {
  const rooms = [];
  for (let r = 0; r < roomCount; r++) {
    const frames = [];
    for (let i = 0; i < frameCount; i++) {
      const status = r === 1 && i === 5 ? -1 : 1;
      frames.push(makeValidFrame(i, status));
    }
    rooms.push({
      id: r,
      boxes: [[-3, 3, 0, 3, 2, 4]],
      frames,
    });
  }
  return rooms;
}

function testStaticSinkScan() {
  const dangerous = /\b(innerHTML|outerHTML|insertAdjacentHTML|document\.write|eval|Function)\b/;
  assert.equal(dangerous.test(GALLERY_SOURCE), false, "gallery.js must have 0 dangerous sinks");
  const lines = GALLERY_SOURCE.split("\n").length;
  assert.ok(lines <= 450, `gallery.js exceeds 450 lines: ${lines}`);
}

function testAdversarialPayloads() {
  const validRoom = makeValidGallery(1, 1)[0];
  const cases = [
    ["xss_img_id", JSON.stringify([{ ...validRoom, id: "<img src=x onerror=alert(1)>" }])],
    ["xss_img_arm", JSON.stringify([{ ...validRoom, frames: [{ ...validRoom.frames[0], arm: "<img src=x onerror=alert(1)>" }] }])],
    ["js_uri_id", JSON.stringify([{ ...validRoom, id: "javascript:alert(1)" }])],
    ["proto_top_level", '{"__proto__":{"polluted":true}}'],
    ["proto_nested", '[{"id":0,"boxes":[],"frames":[{"i":0,"status":-1,"__proto__":{"polluted":true}}]}]'],
    ["proto_unicode", '[{"id":0,"boxes":[],"frames":[{"i":0,"status":-1,"\\u005f\\u005fproto\\u005f\\u005f":{"polluted":true}}]}]'],
    ["constructor_proto", '[{"id":0,"boxes":[],"frames":[{"i":0,"status":-1}],"constructor":{"prototype":{"polluted":true}}}]'],
    ["prototype_key", '[{"id":0,"boxes":[],"frames":[{"i":0,"status":-1}],"prototype":{"polluted":true}}]'],
    ["deep_256_arr", "[".repeat(256) + "]".repeat(256)],
    ["deep_256_obj", '{"a":'.repeat(256) + "1" + "}".repeat(256)],
    ["malformed_json", "{broken json"],
    ["empty_string", ""],
    ["empty_array", "[]"],
    ["missing_frames", JSON.stringify([{ id: 0, boxes: [] }])],
    ["empty_frames", JSON.stringify([{ id: 0, boxes: [], frames: [] }])],
    ["missing_hud", JSON.stringify([{ ...validRoom, frames: [{ ...validRoom.frames[0], hud: undefined }] }])],
    ["string_arm", JSON.stringify([{ ...validRoom, frames: [{ ...validRoom.frames[0], arm: "4.25" }] }])],
    ["bad_fov_zero", JSON.stringify([{ ...validRoom, frames: [{ ...validRoom.frames[0], fov: 0 }] }])],
    ["bad_forward_collinear", JSON.stringify([{ ...validRoom, frames: [{ ...validRoom.frames[0], forward: [0, 1, 0] }] }])],
    ["oversized_16mib", "[" + " ".repeat(16 * 1024 * 1024 + 16) + "]"],
  ];

  for (const [name, payload] of cases) {
    const res = runGallery(payload);
    assert.equal(res.polluted, undefined, `${name}: Object.prototype must not be polluted`);
    assert.equal(res.galleryRef, null, `${name}: invalid payload must be rejected`);
    assert.ok(res.byId.status.textContent.length > 0, `${name}: must show Chinese error text`);
    assert.equal(res.byId.status.textContent.includes("<img"), false, `${name}: must not echo XSS`);
    assert.equal(res.byId.status.textContent.includes("javascript:"), false, `${name}: must not echo URI`);
    assert.equal(res.byId.status.dataset.room, undefined, `${name}: dataset.room must be cleared`);
    assert.equal(res.byId.status.dataset.frame, undefined, `${name}: dataset.frame must be cleared`);
    assert.equal(res.byId.room.disabled, true, `${name}: room control must be disabled`);
    assert.equal(res.byId.frame.disabled, true, `${name}: frame control must be disabled`);
    assert.equal(res.byId.labels.disabled, true, `${name}: labels control must be disabled`);
    res.byId.room.dispatch("input");
    res.byId.frame.dispatch("input");
  }
  return cases.length;
}

function testExtraKeysStrippedAndNullProto() {
  const rooms = makeValidGallery(1, 2);
  rooms[0].extra = "<img src=x onerror=alert(1)>";
  rooms[0].frames[0].href = "javascript:alert(1)";
  const res = runGallery(JSON.stringify(rooms));
  assert.ok(Array.isArray(res.galleryRef), "valid payload with benign extra fields should load");
  assert.equal(Object.getPrototypeOf(res.galleryRef[0]), null, "room must use null prototype");
  assert.equal(Object.getPrototypeOf(res.galleryRef[0].frames[0]), null, "frame must use null prototype");
  assert.equal(Object.getPrototypeOf(res.galleryRef[0].frames[0].hud), null, "hud must use null prototype");
  assert.equal("extra" in res.galleryRef[0], false, "extra XSS field must be stripped");
  assert.equal("href" in res.galleryRef[0].frames[0], false, "extra javascript: URI must be stripped");
}

function testControlBoundsAndClamping() {
  const rooms = makeValidGallery(1, 3);
  const res = runGallery(JSON.stringify(rooms));
  assert.equal(res.byId.room.options.length, 1, "room options synced to 1");
  assert.equal(res.byId.frame.max, "2", "frame max synced to 2");

  res.byId.room.value = "99";
  res.byId.frame.value = "999";
  res.byId.frame.dispatch("input");
  assert.equal(res.byId.status.dataset.room, "0", "out-of-bounds room clamped to 0");
  assert.equal(res.byId.status.dataset.frame, "2", "out-of-bounds frame clamped to 2");

  res.byId.room.value = "-5";
  res.byId.frame.value = "not-a-number";
  res.byId.frame.dispatch("input");
  assert.equal(res.byId.status.dataset.room, "0", "negative room clamped to 0");
  assert.equal(res.byId.status.dataset.frame, "0", "NaN frame clamped to 0");
}

function testValidBaselineRegression() {
  const rooms = makeValidGallery(2, 144);
  const res = runGallery(JSON.stringify(rooms));
  assert.equal(res.byId.status.dataset.room, "0");
  assert.equal(res.byId.status.dataset.frame, "0");
  assert.equal(
    res.byId.status.textContent,
    "帧 0/143 · 镜臂 4.25 m · 16 束 · 双展品在安全框 · 128 个数字图元",
  );
  const hasWall = res.ctx.ops.some((op) => op[0] === "moveTo");
  const hasSafeRect = res.ctx.ops.some((op) => op[0] === "setLineDash" && op[1].length === 2);
  const badgeTexts = res.ctx.ops.filter((op) => op[0] === "fillText").map((op) => op[1]);
  assert.ok(hasWall, "must draw projected room walls");
  assert.ok(hasSafeRect, "must draw safe-box dashed border");
  assert.deepEqual(badgeTexts, ["甲", "乙"], "must draw primary/secondary badges");

  res.ctx.ops.length = 0;
  res.byId.labels.checked = true;
  res.byId.labels.dispatch("input");
  const captionTexts = res.ctx.ops.filter((op) => op[0] === "fillText").map((op) => op[1]);
  assert.equal(captionTexts.length, 66, "must draw 2 badges + 64 HUD labels");
  assert.equal(captionTexts[2], "1");
  assert.equal(captionTexts[65], "64");

  res.ctx.ops.length = 0;
  res.byId.room.value = "1";
  res.byId.frame.value = "5";
  res.byId.frame.dispatch("input");
  assert.equal(res.byId.status.dataset.room, "1");
  assert.equal(res.byId.status.dataset.frame, "5");
  assert.equal(res.byId.status.textContent, "此帧没有通过原生镜位检查，保留空画面。");
  assert.equal(res.ctx.ops.some((op) => op[0] === "arc"), false, "failed frame must keep empty canvas");
}

testStaticSinkScan();
const adversarialCount = testAdversarialPayloads();
testExtraKeysStrippedAndNullProto();
testControlBoundsAndClamping();
testValidBaselineRegression();

console.log(
  JSON.stringify({
    ok: true,
    adversarial_cases_passed: adversarialCount,
    static_dangerous_sinks: 0,
    baseline_2x144_regression: "passed",
  }),
);
