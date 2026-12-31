// 【职责】验证移动端 Web 触控捕获异常兜底、丢 pointerup 自愈、安全复位与并发阴性对照。
// 【上下游】在独立 Node VM 沙箱中加载 layout.js/gestures.js/practice.js 与最小 DOM/PointerEvent 夹具。
// 【不变量】丢抬手与捕获抛错后零幽灵触点、零永久卡键、零残留续发定时器；正常按住保持单键互斥。
// 【复核】node test_l175_web_pointer_recovery.mjs
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { runInNewContext } from "node:vm";

const base = new URL("./cross_platform_runtimes/mobile/touch_practice/", import.meta.url);

function makeEmitter() {
  const map = new Map();
  return {
    addEventListener(type, fn) {
      if (!map.has(type)) {
        map.set(type, []);
      }
      map.get(type).push(fn);
    },
    removeEventListener(type, fn) {
      const list = map.get(type);
      if (!list) {
        return;
      }
      const idx = list.indexOf(fn);
      if (idx >= 0) {
        list.splice(idx, 1);
      }
    },
    dispatch(type, event = {}) {
      for (const fn of [...(map.get(type) || [])]) {
        fn(event);
      }
      return event;
    }
  };
}

function createHarness() {
  let clock = 1000;
  let nextTimerId = 1;
  const timers = new Map();
  const rafs = new Map();
  let nextRafId = 1;
  let scheduleCount = 0;

  const captures = new Set();
  const releaseAttempts = [];
  let setCaptureHook = null;
  let releaseCaptureHook = null;

  const svgEmitter = makeEmitter();
  const winEmitter = makeEmitter();
  const docEmitter = makeEmitter();

  const elements = {
    pad: {
      clientWidth: 780,
      clientHeight: 400,
      dataset: {},
      getBoundingClientRect: () => ({ left: 0, top: 0, width: 780, height: 400 }),
      addEventListener: svgEmitter.addEventListener,
      removeEventListener: svgEmitter.removeEventListener,
      dispatch: svgEmitter.dispatch,
      setPointerCapture(id) {
        if (setCaptureHook) {
          setCaptureHook(id);
        }
        captures.add(id);
      },
      hasPointerCapture(id) {
        return captures.has(id);
      },
      releasePointerCapture(id) {
        releaseAttempts.push(id);
        if (releaseCaptureHook) {
          releaseCaptureHook(id);
        }
        captures.delete(id);
      }
    },
    fingers: { value: "2", onchange: null },
    left: { checked: false, onchange: null },
    haptic: { checked: false },
    gyro: { onclick: null, textContent: "", setAttribute() {} },
    edit: { onclick: null, setAttribute() {} },
    defaults: { onclick: null },
    feed: { textContent: "", dataset: {} },
    axes: { textContent: "", dataset: {} }
  };

  let gestureInstance = null;
  const emitted = [];

  const win = {
    PointerEvent: function PointerEvent() {},
    addEventListener: winEmitter.addEventListener,
    removeEventListener: winEmitter.removeEventListener,
    dispatch: winEmitter.dispatch,
    parent: null,
    opener: null,
    P18Paint: {
      drawLayout() {},
      drawState() {}
    }
  };
  win.parent = win;

  const doc = {
    hidden: false,
    getElementById: id => elements[id],
    addEventListener: docEmitter.addEventListener,
    removeEventListener: docEmitter.removeEventListener,
    dispatch: docEmitter.dispatch
  };

  function fakeSetTimeout(fn, delay) {
    const id = nextTimerId++;
    timers.set(id, { fn, at: clock + Math.max(0, Number(delay) || 0) });
    return id;
  }
  function fakeClearTimeout(id) {
    timers.delete(id);
  }
  function fakeRaf(fn) {
    scheduleCount++;
    const id = nextRafId++;
    rafs.set(id, fn);
    return id;
  }
  function fakeCancelRaf(id) {
    rafs.delete(id);
  }

  const scope = {
    window: win, document: doc, location: { origin: "https://p18.invalid" }, navigator: {},
    localStorage: { getItem: () => "{}", setItem() {} }, performance: { now: () => clock },
    setTimeout: fakeSetTimeout, clearTimeout: fakeClearTimeout,
    requestAnimationFrame: fakeRaf, cancelAnimationFrame: fakeCancelRaf,
    Map, Set, Math, Number, Object, Array, JSON, String, Boolean
  };

  runInNewContext(readFileSync(new URL("layout.js", base), "utf8"), scope);
  runInNewContext(readFileSync(new URL("gestures.js", base), "utf8"), scope);

  const OrigGestures = win.P18Gestures;
  win.P18Gestures = class TrackedGestures extends OrigGestures {
    constructor(layout, emit) {
      super(layout, e => {
        emitted.push(e);
        emit(e);
      });
      gestureInstance = this;
    }
  };

  runInNewContext(readFileSync(new URL("practice.js", base), "utf8"), scope);

  function advance(ms) {
    const target = clock + ms;
    while (true) {
      let nextId = null;
      let nextEntry = null;
      for (const [id, entry] of timers.entries()) {
        if (entry.at <= target && (!nextEntry || entry.at < nextEntry.at)) {
          nextId = id;
          nextEntry = entry;
        }
      }
      if (!nextEntry) {
        break;
      }
      timers.delete(nextId);
      clock = nextEntry.at;
      nextEntry.fn();
    }
    clock = target;
  }

  function flushRaf() {
    const callbacks = [...rafs.values()];
    rafs.clear();
    for (const fn of callbacks) {
      fn();
    }
  }

  function pointerEvent(id, pt, button = 0) {
    return { pointerId: id, clientX: pt.x, clientY: pt.y, button };
  }

  return {
    win,
    svg: elements.pad,
    layout: win.P18Layout,
    get gestures() {
      return gestureInstance;
    },
    captures,
    releaseAttempts,
    timers,
    emitted,
    get scheduleCount() {
      return scheduleCount;
    },
    setSetCaptureHook(fn) {
      setCaptureHook = fn;
    },
    setReleaseCaptureHook(fn) {
      releaseCaptureHook = fn;
    },
    advance,
    flushRaf,
    pointerEvent
  };
}

// 1. 100 rounds of lost pointerup with same pointerId reuse (state machine + practice.js)
{
  const h = createHarness();
  const c = h.gestures;
  const atk = c.layout.buttons.attack;
  const stick = { x: c.layout.home.x, y: c.layout.home.y };
  let lockouts = 0;

  for (let i = 0; i < 100; i++) {
    // Direct state-machine check on stick -> lost up -> same pointerId presses attack
    assert.equal(c.begin(1, stick, 100 + i * 10), true);
    c.move(1, { x: stick.x + 30, y: stick.y });
    const reused = c.begin(1, atk, 105 + i * 10);
    if (!reused) {
      lockouts++;
    }
    assert.equal(reused, true, `round ${i}: same pointerId reuse must succeed`);
    assert.equal(c.owners.has("stick"), false, "old stick owner must be cleared");
    assert.equal(c.owners.get("attack"), 1);
    assert.equal(c.active.size, 1);
  }
  c.end(1, atk, 5000, false);
  assert.equal(lockouts, 0);
  assert.equal(c.active.size, 0);
  assert.equal(c.owners.size, 0);
}

// 2. 100 rounds of lost pointerup with new pointerId takeover after capture loss
{
  const h = createHarness();
  const c = h.gestures;
  const atk = c.layout.buttons.attack;
  let lockouts = 0;

  for (let i = 0; i < 100; i++) {
    const oldId = 1000 + i * 2;
    const newId = oldId + 1;
    h.svg.dispatch("pointerdown", h.pointerEvent(oldId, atk));
    assert.equal(c.owners.get("attack"), oldId);
    assert.equal(h.captures.has(oldId), true);

    // Simulate OS gesture / lost pointerup: browser drops capture without delivering pointerup
    h.captures.delete(oldId);

    // New pointerId presses attack and must reclaim stale owner
    h.svg.dispatch("pointerdown", h.pointerEvent(newId, atk));
    if (c.owners.get("attack") !== newId) {
      lockouts++;
    }
    assert.equal(c.owners.get("attack"), newId, `round ${i}: new pointerId must reclaim attack`);
    assert.equal(c.active.has(oldId), false);
    assert.equal(c.active.size, 1);

    // Normal release closes cleanly
    h.svg.dispatch("pointerup", h.pointerEvent(newId, atk));
    h.captures.delete(newId);
    assert.equal(c.active.size, 0);
    assert.equal(c.owners.size, 0);
  }
  assert.equal(lockouts, 0);
}

// 3. setPointerCapture throwing NotFoundError must not throw, leave ghosts, or leave repeat timer
{
  const h = createHarness();
  const c = h.gestures;
  const atk = c.layout.buttons.attack;
  h.setSetCaptureHook(() => {
    const err = new Error("No active pointer with the given id is found.");
    err.name = "NotFoundError";
    throw err;
  });

  const beforeAttacks = h.emitted.filter(e => e.kind === "attack").length;
  assert.doesNotThrow(() => {
    h.svg.dispatch("pointerdown", h.pointerEvent(77, atk));
  });
  assert.equal(c.active.size, 0, "active must be empty after setPointerCapture rollback");
  assert.equal(c.owners.size, 0, "owners must be empty after setPointerCapture rollback");
  assert.equal(h.timers.size, 0, "no residual repeat timer may remain active");

  const afterDownAttacks = h.emitted.filter(e => e.kind === "attack").length;
  h.advance(350);
  const after350Attacks = h.emitted.filter(e => e.kind === "attack").length;
  assert.equal(after350Attacks, afterDownAttacks, "no ghost repeat attack after 350ms");
  assert.ok(afterDownAttacks >= beforeAttacks);
}

// 4. releasePointerCapture throwing on first ID during reset() must not abort or leave timer
{
  const h = createHarness();
  const c = h.gestures;
  const atk = c.layout.buttons.attack;
  const guard = c.layout.buttons.guard;

  h.svg.dispatch("pointerdown", h.pointerEvent(11, atk));
  h.svg.dispatch("pointerdown", h.pointerEvent(12, guard));
  assert.equal(c.active.size, 2);
  assert.equal(h.timers.size, 1, "attack repeat timer should be armed before reset");

  h.releaseAttempts.length = 0;
  h.setReleaseCaptureHook(id => {
    if (id === 11) {
      const err = new Error("InvalidStateError");
      err.name = "InvalidStateError";
      throw err;
    }
  });

  h.flushRaf();
  const schedulesBefore = h.scheduleCount;
  const attacksBeforeReset = h.emitted.filter(e => e.kind === "attack").length;
  assert.doesNotThrow(() => {
    h.win.dispatch("blur", {});
  });
  assert.deepEqual(h.releaseAttempts, [11, 12], "subsequent IDs must still be released");
  assert.equal(c.active.size, 0);
  assert.equal(c.owners.size, 0);
  assert.equal(h.timers.size, 0, "repeat timer must be cleared even when releasePointerCapture throws");
  assert.ok(h.scheduleCount > schedulesBefore, "schedule() must still run after reset()");

  h.advance(350);
  assert.equal(
    h.emitted.filter(e => e.kind === "attack").length,
    attacksBeforeReset,
    "no ghost attack event after 350ms following reset()"
  );
}

// 5. window pointerup/pointercancel, pagehide, and svg contextmenu
{
  const h = createHarness();
  const c = h.gestures;
  const atk = c.layout.buttons.attack;
  const guard = c.layout.buttons.guard;
  const stick = { x: c.layout.home.x, y: c.layout.home.y };

  // window pointerup closes active pointer
  h.svg.dispatch("pointerdown", h.pointerEvent(21, atk));
  assert.equal(c.active.size, 1);
  h.win.dispatch("pointerup", h.pointerEvent(21, atk));
  h.captures.delete(21);
  assert.equal(c.active.size, 0);
  assert.equal(c.owners.size, 0);
  assert.equal(h.timers.size, 0);

  // window pointercancel closes active pointer
  h.svg.dispatch("pointerdown", h.pointerEvent(22, guard));
  assert.equal(c.active.size, 1);
  h.win.dispatch("pointercancel", h.pointerEvent(22, guard));
  h.captures.delete(22);
  assert.equal(c.active.size, 0);
  assert.equal(c.owners.size, 0);

  // window pagehide triggers full background reset
  h.svg.dispatch("pointerdown", h.pointerEvent(23, atk));
  h.svg.dispatch("pointerdown", h.pointerEvent(24, stick));
  assert.equal(c.active.size, 2);
  h.win.dispatch("pagehide", {});
  assert.equal(c.active.size, 0);
  assert.equal(c.owners.size, 0);
  assert.equal(h.timers.size, 0);

  // svg contextmenu prevents default
  const ctxEvent = {
    defaultPrevented: false,
    preventDefault() {
      this.defaultPrevented = true;
    }
  };
  h.svg.dispatch("contextmenu", ctxEvent);
  assert.equal(ctxEvent.defaultPrevented, true, "svg contextmenu must call preventDefault()");
}

// 6. 1,000 rounds of 5-finger concurrent normal negative control + single-key mutual exclusion
{
  const h = createHarness();
  const c = h.gestures;
  const stick = { x: c.layout.home.x, y: c.layout.home.y };
  const camera = { x: 400, y: 120 };
  const atk = c.layout.buttons.attack;
  const guard = c.layout.buttons.guard;
  const wheel = c.layout.buttons.wheel;
  let ghosts = 0;

  for (let i = 0; i < 1000; i++) {
    const baseId = 10000 + i * 6;
    const pts = [
      [baseId + 0, stick],
      [baseId + 1, camera],
      [baseId + 2, atk],
      [baseId + 3, guard],
      [baseId + 4, wheel]
    ];
    for (const [id, pt] of pts) {
      h.svg.dispatch("pointerdown", h.pointerEvent(id, pt));
    }
    assert.equal(c.active.size, 5);
    assert.equal(c.owners.size, 5);

    // 6th finger pressing attack while finger 2 still holds valid capture must be rejected
    const intruderId = baseId + 5;
    h.svg.dispatch("pointerdown", h.pointerEvent(intruderId, atk));
    assert.equal(c.owners.get("attack"), baseId + 2, "active capture must preserve single-key mutual exclusion");
    assert.equal(c.active.has(intruderId), false, "intruder finger must not be admitted");
    assert.equal(c.active.size, 5);

    // Move stick & camera
    h.svg.dispatch("pointermove", h.pointerEvent(baseId + 0, { x: stick.x + 20, y: stick.y }));
    h.svg.dispatch("pointermove", h.pointerEvent(baseId + 1, { x: camera.x + 15, y: camera.y }));

    // Release all 5 fingers
    for (const [id, pt] of pts) {
      h.svg.dispatch("pointerup", h.pointerEvent(id, pt));
      h.captures.delete(id);
    }
    ghosts += c.active.size + c.owners.size;
  }
  assert.equal(ghosts, 0, "1,000 rounds of 5-finger concurrency must produce 0 ghosts");
  assert.equal(h.timers.size, 0);
}

console.log("WEB_100_LOST_UP_LOCKOUTS=0");
console.log("WEB_1000_CLEAN_GHOSTS=0");
console.log("l175 web pointer recovery: all fault-injection, lifecycle, and 5-finger concurrency checks pass");
