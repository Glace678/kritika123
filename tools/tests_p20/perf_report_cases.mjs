// 【模块职责】区分道场里实时节拍显示与操作员已经冻结的 F9 导出。
// 【上游入口与下游输出】由 perf_display 正常回归入口调用，自有 HUD 与模拟的同源异步应答。
// 【线程模型与不变量】旧房间不可写新房间；同一房间旧回执不回拨实时刻度。
// 【安全修改指南】保留正在展示的快照与明确导出的报告两个独立断言。
import assert from "node:assert/strict";
import { createServer } from "node:http";

// Same-lesson refreshes coalesce, but a snapshot from an old lesson cannot satisfy a new request.
async function checkReportLessonOwnership(createPane) {
  const pane = createPane();
  const replies = [], signals = [];
  const originalFetch = globalThis.fetch;
  globalThis.fetch = (_url, options) => {
    signals.push(options.signal);
    return new Promise(resolve => replies.push(resolve));
  };
  const ok = value => ({ ok: true, json: async () => ({ lesson: value }) });
  try {
    pane.m.raf.push(18);
    pane.m.hud.push(0.25);
    pane.m.net.accept(0, 2, 4, 10);
    pane.m.guardApplied(true, 10, 18);
    pane.m.draw(26, 1, { player_guard: true }, 20);
    const first = pane.report();
    assert.equal(first, pane.report());
    pane.newLesson();
    assert.equal(signals[0].aborted, true, "superseded owner report was not canceled at lesson switch");
    const second = pane.report();
    assert.equal(replies.length, 2, "a new lesson can request its own report immediately");
    replies[0]({ ok: false });
    await first;
    assert.equal(second, pane.report(), "a late previous failure cannot clear an active report");
    assert.equal(pane.frozen, null, "a stale failure cannot publish a report");
    replies[1](ok(2));
    await second;
    const prior = pane.frozen;
    verifyFrozenWindow(prior);
    pane.m.guardApplied(false, 30, 39);
    pane.m.draw(56, 2, { player_guard: false }, 42);
    assert.equal(pane.m.current().guard_command_ack_p50_ms, 9);
    assert.equal(pane.m.current().guard_ack_state_to_canvas_submit_p50_ms, 26);
    const late = pane.report();
    pane.newLesson();
    assert.equal(signals[2].aborted, true, "later superseded owner report was not canceled");
    assert.equal(pane.frozen, prior, "the last explicitly frozen export remains available");
    const current = pane.report();
    replies[3](ok(3));
    await current;
    replies[2](ok(2));
    await late;
    assert.deepEqual(pane.frozen.authoritative_owner, { lesson: 3 });
    assert.deepEqual(pane.m.owner, { lesson: 3 });
  } finally {
    globalThis.fetch = originalFetch;
  }
}

function verifyFrozenWindow(prior) {
  assert.equal(prior.accepted_guard_transition_samples, 0, "old room guard acknowledgements escaped");
  assert.equal(prior.matched_guard_canvas_samples, 0, "old room canvas samples escaped");
  assert.equal(prior.guard_command_ack_p50_ms, null);
  assert.equal(prior.guard_ack_state_to_canvas_submit_p50_ms, null);
  assert.equal(prior.frame_intervals_collected, 1, "continuous browser frames stay sampled");
  assert.deepEqual(prior.hud_update_durations_ms, [0.25], "HUD cost was not reset to improve performance");
  assert.equal(prior.net.probe_samples, 1, "continuous HTTP observation stays intact");
}

async function checkLiveAndFrozen(createPane) {
  const pane = createPane(), originalFetch = globalThis.fetch, replies = [];
  globalThis.fetch = () => new Promise(resolve => replies.push(resolve));
  try {
    const sample = (n) => ({samples: n, last_work_ms: n / 100, source: "authoritative_dojo_tick_wall"});
    const observe = n => pane.m.draw(performance.now(), 0.25, { perf_owner: sample(n) });
    observe(40);
    const first = pane.report();
    observe(42);
    const rich = {samples: 41, window: 41, p95_work_ms: 0.5, last: sample(41)};
    replies.shift()({ok: true, json: async () => rich});
    await first;
    assert.deepEqual(pane.frozen.authoritative_owner, rich);
    const completed = pane.m.owner?.samples;
    const second = pane.report();
    observe(43);
    const observedAt = pane.m.ownerAt;
    replies.shift()({ok: false});
    await second;
    assert.equal(pane.frozen.authoritative_owner, null);
    const afterFailure = pane.m.owner?.samples ?? null;
    observe(39);
    assert.deepEqual([completed, afterFailure, pane.m.owner?.samples, pane.m.ownerAt === observedAt],
      [42, 43, 43, true], "older or failed reports must not replace a real, more recent live tick");
    pane.newLesson();
    observe(1);
    assert.equal(pane.m.owner.samples, 1, "a new lesson starts its own count");
    pane.m.observeOwner(sample(0), pane.m.ownerAt + 60_001);
    assert.equal(pane.m.owner.samples, 0, "an expired tick cannot suppress later observations");
  } finally {
    globalThis.fetch = originalFetch;
  }
}

async function checkUnconsumedErrorBody(createPane, nativeFetch, report = false) {
  const pane = createPane(), previousFetch = globalThis.fetch;
  let finishResponse, reportClosed, deadline;
  const closed = new Promise(resolve => {
    reportClosed = resolve;
  });
  const server = createServer((_request, response) => {
    response.writeHead(503, { "Content-Type": "text/plain", "Connection": "close" });
    response.write("part one");
    finishResponse = () => response.end(" and final part");
    response.once("close", () => reportClosed(!response.writableEnded));
  });
  await new Promise((ready, reject) => server.once("error", reject).listen(0, "127.0.0.1", ready));
  const base = "http://127.0.0.1:" + server.address().port + "/";
  globalThis.fetch = (url, options) => nativeFetch(new URL(url, base), options);
  try {
    pane.set(1);
    if (report) {
      await pane.report();
      assert.equal(pane.frozen.authoritative_owner, null);
    } else {
      await pane.probe();
      assert.equal(pane.m.net.data().http_failure_fraction, 1);
    }
    assert.equal(typeof finishResponse, "function", "the server actually sent the 503 header");
    const fallback = new Promise(resolve => {
      deadline = setTimeout(() => resolve(false), report ? 450 : 1500);
    });
    const kind = report ? "owner-report" : "probe";
    assert.equal(await Promise.race([closed, fallback]), true,
      "unread " + kind + " HTTP error body was not released");
    if (!report) {
      assert.equal(pane.m.net.data().probe_samples, 1, "one rejected status is one attempt");
    }
  } finally {
    clearTimeout(deadline);
    finishResponse?.();
    pane.set(0);
    globalThis.fetch = previousFetch;
    await new Promise(done => server.close(done));
  }
}

async function checkSupersededNativeOwner(createPane, nativeFetch) {
  const pane = createPane(), previousFetch = globalThis.fetch;
  let started, closed, oldResponse, timer;
  const oldStarted = new Promise(resolve => {
    started = resolve;
  });
  const oldClosed = new Promise(resolve => {
    closed = resolve;
  });
  const server = createServer((_request, response) => {
    if (!oldResponse) {
      oldResponse = response;
      response.writeHead(200, { "Content-Type": "application/json", "Connection": "close" });
      response.write('{"lesson":');
      response.once("close", () => closed(!response.writableEnded));
      started();
    } else {
      response.writeHead(200, { "Content-Type": "application/json" });
      response.end('{"lesson":2}');
    }
  });
  await new Promise((ready, reject) => server.once("error", reject).listen(0, "127.0.0.1", ready));
  const base = "http://127.0.0.1:" + server.address().port + "/";
  globalThis.fetch = (url, options) => nativeFetch(new URL(url, base), options);
  try {
    const previous = pane.report();
    await oldStarted;
    pane.newLesson();
    const next = pane.report();
    assert.equal(next, pane.report());
    const cutoff = new Promise(resolve => {
      timer = setTimeout(() => resolve(false), 300);
    });
    assert.equal(await Promise.race([oldClosed, cutoff]), true,
      "old owner HTTP body stayed open after new lesson");
    await Promise.all([previous, next]);
    assert.deepEqual(pane.frozen.authoritative_owner, { lesson: 2 });
    assert.deepEqual(pane.m.owner, { lesson: 2 });
  } finally {
    clearTimeout(timer);
    if (oldResponse && !oldResponse.destroyed) {
      oldResponse.end();
    }
    globalThis.fetch = previousFetch;
    await new Promise(done => server.close(done));
  }
}

function checkVisibleReplacements(createPane) {
  const pane = createPane(), observed = [];
  const submit = n => pane.submit({ marker: n });
  pane.set(1);
  submit(1);
  submit(2);
  observed.push(pane.m.replaced);
  document.hidden = true;
  pane.set(1);
  submit(3);
  submit(4);
  observed.push(pane.m.replaced);
  document.hidden = false;
  pane.set(1);
  submit(5);
  observed.push(pane.m.replaced);
  submit(6);
  observed.push(pane.m.replaced);
  pane.set(0);
  submit(7);
  pane.set(1);
  submit(8);
  observed.push(pane.m.replaced);
  assert.equal(pane.pending.marker, 8, "coalescing always retains the newest game state");
  pane.canvasFrame();
  assert.equal(pane.m.drawn, 1);
  assert.deepEqual(observed, [1, 1, 1, 2, 2], "only drops within one visible observation count");
  pane.set(0);
}

export async function checkReportCases(createPane, nativeFetch) {
  checkVisibleReplacements(createPane);
  await checkUnconsumedErrorBody(createPane, nativeFetch);
  await checkUnconsumedErrorBody(createPane, nativeFetch, true);
  await checkReportLessonOwnership(createPane);
  await checkSupersededNativeOwner(createPane, nativeFetch);
  await checkLiveAndFrozen(createPane);
}
