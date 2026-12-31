// 【模块职责】验证 room.js 的请求取消、空扇区清屏与卸载回收契约。
// 【上游入口与下游输出】Node 直接加载生产 room.js，输出各场景回归断言结果。
// 【线程模型与不变量】单线程可控异步队列，不访问网络或真实文件系统。
// 【安全修改指南】保持对生产模块真实行为的验证，不弱化并发与清屏断言。
import assert from "node:assert/strict";

function makeAbortError() {
  const err = new Error("The operation was aborted.");
  err.name = "AbortError";
  return err;
}

class MiniNode {
  constructor(tag, text = "") {
    this.tagName = tag;
    this.children = [];
    this.attrs = new Map();
    this._text = text;
    this.value = "";
    this.max = 0;
    this.onclick = null;
    this.onchange = null;
    this.oninput = null;
  }
  get textContent() {
    if (this.children.length === 0) {
      return this._text;
    }
    return this.children.map((c) => c.textContent).join("");
  }
  set textContent(v) {
    this.children = [];
    this._text = String(v);
  }
  append(...nodes) {
    this.children.push(...nodes);
  }
  replaceChildren(...nodes) {
    this.children = [...nodes];
    this._text = "";
    if (this.tagName === "select") {
      this.value = nodes.length ? String(nodes[0].value) : "";
    }
  }
  setAttribute(k, v) {
    this.attrs.set(k, String(v));
  }
  getAttribute(k) {
    return this.attrs.has(k) ? this.attrs.get(k) : null;
  }
  removeAttribute(k) {
    this.attrs.delete(k);
  }
}

class MiniCanvas extends MiniNode {
  constructor(width, height) {
    super("canvas");
    this.width = width;
    this.height = height;
    this.clearCalls = 0;
    this.putCalls = 0;
    this._ctx = {
      createImageData: (w, h) => ({ data: new Uint8ClampedArray(w * h * 4) }),
      putImageData: () => {
        this.putCalls += 1;
      },
      clearRect: () => {
        this.clearCalls += 1;
      },
    };
  }
  getContext() {
    return this._ctx;
  }
}

function createFixture() {
  const ids = [
    "stage", "sector", "filter", "clock", "weather", "totals",
    "source", "drawing", "detail", "links", "status",
  ];
  const elements = new Map();
  for (const id of ids) {
    const tag = id === "stage" || id === "sector" ? "select" : "div";
    elements.set(id, new MiniNode(tag));
  }
  elements.set("sky", new MiniCanvas(16, 8));
  elements.get("clock").value = "0";
  const listeners = new Map();
  const win = {
    addEventListener(type, fn) {
      if (!listeners.has(type)) {
        listeners.set(type, new Set());
      }
      listeners.get(type).add(fn);
    },
    removeEventListener(type, fn) {
      listeners.get(type)?.delete(fn);
    },
    dispatch(type) {
      for (const fn of [...(listeners.get(type) ?? [])]) {
        fn();
      }
    },
    listenerCount(type) {
      return listeners.get(type)?.size ?? 0;
    },
  };
  const doc = {
    getElementById: (id) => elements.get(id),
    createElement: (tag) => new MiniNode(tag),
    createElementNS: (_ns, tag) => new MiniNode(tag),
    createTextNode: (text) => new MiniNode("#text", String(text)),
  };
  class MiniOption extends MiniNode {
    constructor(text, value) {
      super("option", text);
      this.value = String(value);
    }
  }
  return { elements, win, doc, Option: MiniOption };
}

function bindAbortablePromise({ part, isNav, signal, responder, deferNav, pending, onSettled, onAborted }) {
  return new Promise((resolve, reject) => {
    let settled = false;
    const finish = () => {
      if (!settled) {
        settled = true;
        onSettled(isNav);
      }
    };
    const onAbort = () => {
      if (settled) {
        return;
      }
      finish();
      onAborted(isNav);
      reject(makeAbortError());
    };
    if (signal?.aborted) {
      onAbort();
      return;
    }
    signal?.addEventListener("abort", onAbort, { once: true });
    const deliver = () => {
      if (settled) {
        return;
      }
      signal?.removeEventListener("abort", onAbort);
      finish();
      const body = responder(part);
      resolve({ ok: body !== null, json: async () => body });
    };
    if (isNav && deferNav) {
      pending.push({ part, deliver, signal });
    } else {
      queueMicrotask(deliver);
    }
  });
}

function createFetchHarness(responder, { deferNav = false } = {}) {
  const pending = [];
  const signals = [];
  let inFlightNav = 0;
  let peakInFlightNav = 0;
  let abortedNav = 0;
  let totalNav = 0;

  function fetchStub(url, init = {}) {
    const part = String(url);
    const isNav = part.startsWith("stage/") || part.startsWith("sector/");
    const signal = init.signal;
    if (isNav) {
      assert.ok(signal instanceof AbortSignal, `missing AbortSignal for ${part}`);
      totalNav += 1;
      inFlightNav += 1;
      peakInFlightNav = Math.max(peakInFlightNav, inFlightNav);
      signals.push({ part, signal });
    }
    return bindAbortablePromise({
      part,
      isNav,
      signal,
      responder,
      deferNav,
      pending,
      onSettled: (nav) => {
        if (nav) {
          inFlightNav -= 1;
        }
      },
      onAborted: (nav) => {
        if (nav) {
          abortedNav += 1;
        }
      },
    });
  }

  return {
    fetchStub,
    pending,
    signals,
    stats: () => ({ inFlightNav, peakInFlightNav, abortedNav, totalNav }),
    flushOne() {
      const next = pending.shift();
      next?.deliver();
      return next;
    },
  };
}

async function settleMicrotasks(turns = 12) {
  for (let i = 0; i < turns; i += 1) {
    await Promise.resolve();
  }
}

function buildSectorRow(secId) {
  const stageId = Math.floor(secId / 100);
  const gates =
    stageId === 1
      ? [
          {
            label: "Warp_To_3",
            point: [10, 20],
            destinations: [
              { stage: "Stage_3", sector: "Sector01", gate: "Entry", matching_sector_rows: [301] },
              { stage: "Stage_X", sector: "Dup", gate: "G", matching_sector_rows: [101, 301] },
            ],
          },
        ]
      : [];
  return {
    id: secId,
    stage: stageId,
    stage_label: `Stage_${stageId}`,
    label: "Sector01",
    registered: true,
    resource: `/Database/Stage/Stage_${stageId}.xml`,
    mapref: `Map_${stageId}`,
    points: [
      [0, 0],
      [10, 0],
      [10, 20],
    ],
    gates,
  };
}

function buildDataset(stageCount = 505) {
  const rows = Array.from({ length: stageCount }, (_, idx) => ({
    id: idx + 1,
    label: `Stage_${idx + 1}`,
    registered: idx + 1 !== 2,
    resource: `/Database/Stage/Stage_${idx + 1}.xml`,
  }));
  const skyRows = [[0, 12, 45, "SUNNY", 0.2, 0.5, 0.6, 0.7]];
  return (part) => {
    if (part === "summary") {
      return {
        registry_entries: stageCount,
        definitions: stageCount,
        sectors: stageCount,
        original_points: stageCount * 3,
      };
    }
    if (part === "stages") {
      return { rows };
    }
    if (part === "sky") {
      return { rows: skyRows };
    }
    if (part === "stage/2") {
      return { id: 2, label: "Stage_2", sectors: [] };
    }
    if (part.startsWith("stage/")) {
      const id = Number(part.slice(6));
      return { id, label: `Stage_${id}`, sectors: [{ id: id * 100 + 1, label: "Sector01" }] };
    }
    if (part.startsWith("sector/")) {
      return buildSectorRow(Number(part.slice(7)));
    }
    return null;
  };
}

let importSeq = 0;
async function mountRoom(responder, options = {}) {
  const fixture = createFixture();
  const harness = createFetchHarness(responder, options);
  globalThis.document = fixture.doc;
  globalThis.window = fixture.win;
  globalThis.Option = fixture.Option;
  globalThis.fetch = harness.fetchStub;
  importSeq += 1;
  await import(`./room.js?case=${importSeq}`);
  await settleMicrotasks();
  return { ...fixture, harness };
}

async function test500RapidStageSwitches() {
  const { elements, harness, win } = await mountRoom(buildDataset(505), { deferNav: true });
  // Complete initial boot navigation (stage/1 -> sector/101).
  harness.flushOne();
  await settleMicrotasks();
  harness.flushOne();
  await settleMicrotasks();
  assert.equal(elements.get("detail").textContent.includes("Stage_1 / Sector01"), true);

  const stageEl = elements.get("stage");
  for (let i = 1; i <= 500; i += 1) {
    stageEl.value = String(i + 2);
    stageEl.onchange();
  }
  await settleMicrotasks();

  const midStats = harness.stats();
  assert.equal(midStats.abortedNav, 499, "499 superseded stage requests must be aborted");
  assert.equal(midStats.peakInFlightNav, 1, "peak in-flight navigation requests must be <= 1");
  assert.equal(midStats.inFlightNav, 1, "only the 500th stage request should remain in flight");
  assert.equal(
    elements.get("status").textContent,
    "只读图纸；未加载地图体。",
    "AbortError must not overwrite status bar",
  );

  // Flush the 500th stage (stage/502) and its sector (sector/50201).
  while (harness.pending.length > 0) {
    harness.flushOne();
    await settleMicrotasks();
  }
  assert.equal(harness.stats().inFlightNav, 0);
  assert.equal(elements.get("detail").textContent.includes("Stage_502 / Sector01"), true);
  assert.ok(elements.get("drawing").children.length > 0);
  assert.equal(elements.get("status").textContent, "只读图纸；未加载地图体。");
  win.dispatch("pagehide");
}

async function testEmptySectorAndFilterClear() {
  const { elements, win } = await mountRoom(buildDataset(5));
  assert.ok(elements.get("drawing").children.length > 0, "Stage 1 should render SVG");
  assert.ok(elements.get("drawing").getAttribute("viewBox"), "Stage 1 should set viewBox");
  assert.ok(elements.get("links").children.length > 0, "Stage 1 should render gate links");

  // Switch to zero-sector Stage 2.
  elements.get("stage").value = "2";
  elements.get("stage").onchange();
  await settleMicrotasks();

  assert.equal(elements.get("sector").children.length, 0, "sector select must be empty");
  assert.equal(elements.get("drawing").children.length, 0, "#drawing must be cleared");
  assert.equal(elements.get("drawing").getAttribute("viewBox"), null, "viewBox must be removed");
  assert.equal(elements.get("links").children.length, 0, "#links must be cleared");
  assert.equal(elements.get("source").textContent, "", "#source must be cleared");
  assert.equal(elements.get("detail").textContent, "", "#detail must be cleared");
  assert.equal(elements.get("status").textContent, "该关卡来源行无扇区定义。");

  // Filter with no matches (!id branch).
  elements.get("filter").value = "NoSuchStageRow";
  elements.get("filter").oninput();
  await settleMicrotasks();
  assert.equal(elements.get("status").textContent, "无匹配的原文来源。");
  win.dispatch("pagehide");
}

async function testCrossStageGateAndDoubleClick() {
  const { elements, harness, win } = await mountRoom(buildDataset(5), { deferNav: true });
  harness.flushOne();
  await settleMicrotasks();
  harness.flushOne();
  await settleMicrotasks();

  const linkRow = elements.get("links").children[0];
  assert.ok(linkRow.textContent.includes("（未找到唯一原文）"), "ambiguous gate text preserved");
  const gateBtn = linkRow.children.find((node) => node.tagName === "button");
  assert.ok(gateBtn, "unique gate button must exist");

  // Rapid double-click on gate button.
  gateBtn.onclick();
  gateBtn.onclick();
  await settleMicrotasks();
  assert.equal(harness.stats().abortedNav, 1, "first click request must be aborted");
  assert.equal(elements.get("status").textContent, "只读图纸；未加载地图体。");

  // Deliver second sector/301 -> triggers cross-stage stage/3 using same AbortController.
  while (harness.pending.length > 0) {
    harness.flushOne();
    await settleMicrotasks();
  }
  const lastTwo = harness.signals.slice(-2);
  assert.equal(lastTwo[0].part, "sector/301");
  assert.equal(lastTwo[1].part, "stage/3");
  assert.equal(lastTwo[0].signal, lastTwo[1].signal, "cross-stage load must share AbortSignal");
  assert.equal(lastTwo[1].signal.aborted, false, "cross-stage load must not self-abort");
  assert.equal(elements.get("stage").value, 3);
  assert.equal(elements.get("detail").textContent.includes("Stage_3 / Sector01"), true);
  win.dispatch("pagehide");
}

async function testPagehideDispose() {
  const { elements, harness, win } = await mountRoom(buildDataset(5), { deferNav: true });
  harness.flushOne();
  await settleMicrotasks();
  harness.flushOne();
  await settleMicrotasks();
  assert.equal(win.listenerCount("pagehide"), 1);

  // Start an in-flight navigation, then fire pagehide.
  elements.get("stage").value = "3";
  elements.get("stage").onchange();
  await settleMicrotasks();
  assert.equal(harness.stats().inFlightNav, 1);

  win.dispatch("pagehide");
  await settleMicrotasks();

  assert.equal(harness.stats().inFlightNav, 0, "in-flight request must be aborted on pagehide");
  assert.equal(harness.stats().abortedNav, 1);
  assert.equal(win.listenerCount("pagehide"), 0, "pagehide listener must be removed");
  assert.equal(elements.get("clock").oninput, null);
  assert.equal(elements.get("filter").oninput, null);
  assert.equal(elements.get("stage").onchange, null);
  assert.equal(elements.get("sector").onchange, null);
  assert.equal(elements.get("drawing").children.length, 0);
  assert.equal(elements.get("drawing").getAttribute("viewBox"), null);
  assert.equal(elements.get("links").children.length, 0);
  assert.equal(elements.get("source").textContent, "");
  assert.equal(elements.get("detail").textContent, "");
  assert.equal(elements.get("stage").children.length, 0);
  assert.equal(elements.get("sector").children.length, 0);
  assert.equal(elements.get("sky").width, 0);
  assert.equal(elements.get("sky").height, 0);
  assert.ok(elements.get("sky").clearCalls >= 1);
}

await test500RapidStageSwitches();
await testEmptySectorAndFilterClear();
await testCrossStageGateAndDoubleClick();
await testPagehideDispose();
console.log("test_l177_room_lifecycle: all 4 lifecycle regression suites passed");
