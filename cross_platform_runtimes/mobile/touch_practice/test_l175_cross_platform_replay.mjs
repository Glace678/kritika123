// 【职责】L175 跨端（Android vs Web）触控黄金轨迹 0 偏差回放、practice.js 生命周期与千轮 5 指并发压测门禁。
// 【上下游】编译并驱动真实 Android TouchController（TestL175GoldenRunner）与 vm 加载的 Web layout.js/gestures.js/practice.js。
// 【复核】node cross_platform_runtimes/mobile/touch_practice/test_l175_cross_platform_replay.mjs
import assert from "node:assert/strict";
import { execFileSync } from "node:child_process";
import { mkdtempSync, readFileSync, rmSync, readdirSync } from "node:fs";
import { tmpdir } from "node:os";
import { join, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import { runInNewContext } from "node:vm";

const HERE = fileURLToPath(new URL(".", import.meta.url));
const REPO_ROOT = resolve(HERE, "../../..");
const ANDROID_MAIN = join(REPO_ROOT, "cross_platform_runtimes/android/input/src/main/java/org/jfzr/touch");
const ANDROID_TEST = join(REPO_ROOT, "cross_platform_runtimes/android/input/src/test/java/org/jfzr/touch");
const EPS = 1e-6;
const P99_BUDGET_MS = 8.0;

function mulberry32(seed) {
  let a = seed >>> 0;
  return function next() {
    a |= 0;
    a = (a + 0x6D2B79F5) | 0;
    let t = Math.imul(a ^ (a >>> 15), 1 | a);
    t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t;
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
}

function compileAndroidRunner(classesDir) {
  const mainFiles = readdirSync(ANDROID_MAIN)
    .filter(f => f.endsWith(".java"))
    .sort()
    .map(f => join(ANDROID_MAIN, f));
  const testFiles = [
    join(ANDROID_TEST, "TouchOracle.java"),
    join(ANDROID_TEST, "TouchTrace.java"),
    join(ANDROID_TEST, "TestL175GoldenRunner.java")
  ];
  execFileSync(
    "javac",
    ["-encoding", "UTF-8", "-Xlint:all,-options", "-Werror", "--release", "8", "-d", classesDir, ...mainFiles],
    { stdio: "pipe" }
  );
  execFileSync(
    "javac",
    ["-encoding", "UTF-8", "-Xlint:all,-options", "-Werror", "--release", "21", "-cp", classesDir, "-d", classesDir, ...testFiles],
    { stdio: "pipe" }
  );
}

function runJavaCommands(classesDir, commands) {
  const input = commands.map(c => JSON.stringify(c)).join("\n") + "\n";
  const stdout = execFileSync(
    "java",
    ["-Xmx512m", "-cp", classesDir, "org.jfzr.touch.TestL175GoldenRunner"],
    { input, encoding: "utf8", maxBuffer: 16 * 1024 * 1024 }
  );
  return stdout
    .trim()
    .split("\n")
    .filter(Boolean)
    .map(line => JSON.parse(line));
}

function loadWebCore() {
  const scope = { window: {} };
  for (const name of ["layout.js", "gestures.js"]) {
    runInNewContext(readFileSync(join(HERE, name), "utf8"), scope);
  }
  return scope.window;
}

function activeMaskOf(gestures) {
  let mask = 0;
  for (const id of gestures.active.keys()) {
    mask |= 1 << id;
  }
  return mask;
}

function runGoldenCrossPlatformReplay(classesDir) {
  const W = 780;
  const H = 400;
  const EDGE = 12;

  const web = loadWebCore();
  const pad = web.P18Layout.make(W, H, 2, false);
  const r = pad.stickRadius;

  // Build shared deterministic golden trajectory
  const cmds = [];
  cmds.push({ op: "init", left: EDGE, top: EDGE, right: W - EDGE, bottom: H - EDGE });

  // 1. Hit-zone parity checks (upper-left stick, open right camera, safe edge)
  cmds.push({ op: "hit", x: 120, y: 80 });
  cmds.push({ op: "hit", x: 500, y: 150 });
  cmds.push({ op: "hit", x: 5, y: 150 });
  cmds.push({ op: "hit", x: 775, y: 200 });

  // 2. Upper-left stick down + 10% deadzone + upward +Z + diagonal + sprint hysteresis (1.25/0.80/250ms)
  const ox = 120;
  const oy = 180;
  cmds.push({ op: "down", id: 1, x: ox, y: oy, t: 1000 });
  // Inside 10% deadzone (0.08 * r)
  cmds.push({ op: "move", id: 1, x: ox, y: oy - 0.08 * r, t: 1020 });
  // On 10% deadzone boundary (0.10 * r)
  cmds.push({ op: "move", id: 1, x: ox, y: oy - 0.10 * r, t: 1040 });
  // Above deadzone upward (+Z > 0)
  cmds.push({ op: "move", id: 1, x: ox, y: oy - 0.50 * r, t: 1060 });
  // Diagonal drag (up-right)
  cmds.push({ op: "move", id: 1, x: ox + 0.60 * r, y: oy - 0.45 * r, t: 1080 });
  // Enter outer sprint zone (> 1.25 * r) at t=1100
  cmds.push({ op: "move", id: 1, x: ox, y: oy - 1.35 * r, t: 1100 });
  cmds.push({ op: "sprinting", t: 1349 }); // 249ms -> false
  cmds.push({ op: "sprinting", t: 1350 }); // 250ms -> true
  // Move still > 1.25 at t=1360 -> latches sprint=true
  cmds.push({ op: "move", id: 1, x: ox, y: oy - 1.30 * r, t: 1360 });
  // Pull back into hysteresis band [0.80, 1.25] -> stays sprinting=true
  cmds.push({ op: "move", id: 1, x: ox, y: oy - 0.85 * r, t: 1380 });
  cmds.push({ op: "move", id: 1, x: ox, y: oy - 0.805 * r, t: 1400 });
  // Pull below 0.80 -> sprint clears
  cmds.push({ op: "move", id: 1, x: ox, y: oy - 0.78 * r, t: 1420 });
  // Re-enter outer sprint zone & hold 250ms, then pull into deadzone -> clears
  cmds.push({ op: "move", id: 1, x: ox, y: oy - 1.40 * r, t: 1500 });
  cmds.push({ op: "move", id: 1, x: ox, y: oy - 1.40 * r, t: 1750 });
  cmds.push({ op: "move", id: 1, x: ox, y: oy - 0.05 * r, t: 1770 });

  // 3. Multi-finger concurrent stick + camera drag (seeded deterministic points)
  const rng = mulberry32(1752026);
  cmds.push({ op: "down", id: 2, x: 500, y: 150, t: 1800 });
  let curT = 1800;
  for (let i = 0; i < 30; i++) {
    curT += 25;
    const angle = rng() * Math.PI * 2;
    const mag = rng() * 1.5 * r;
    cmds.push({
      op: "move",
      id: 1,
      x: ox + Math.cos(angle) * mag,
      y: oy + Math.sin(angle) * mag,
      t: curT
    });
    curT += 10;
    cmds.push({
      op: "move",
      id: 2,
      x: 480 + rng() * 60,
      y: 120 + rng() * 60,
      t: curT
    });
  }
  curT += 20;
  cmds.push({ op: "up", id: 2, x: 510, y: 140, t: curT });
  curT += 20;
  cmds.push({ op: "up", id: 1, x: ox, y: oy, t: curT });

  // 4. Monotonic clock violation (backward timestamp) -> both reject and reset
  curT += 20;
  cmds.push({ op: "down", id: 3, x: 120, y: 80, t: curT });
  cmds.push({ op: "move", id: 3, x: 120, y: 20, t: curT - 1 }); // backward!

  // 5. Recovery after monotonic reset
  curT += 50;
  cmds.push({ op: "down", id: 4, x: 120, y: 80, t: curT });
  curT += 20;
  cmds.push({ op: "move", id: 4, x: 120, y: 40, t: curT });
  curT += 20;
  cmds.push({ op: "cancel", t: curT });

  // Execute on Java
  const javaOut = runJavaCommands(classesDir, cmds);
  assert.equal(javaOut.length, cmds.length, "Java output frame count mismatch");

  // Execute identical trajectory on Web
  const webEvents = [];
  let webMoveX = 0;
  let webMoveZ = 0;
  const gestures = new web.P18Gestures(pad, e => {
    webEvents.push(e);
    if (e.kind === "move") {
      webMoveX = e.x;
      webMoveZ = e.z;
    }
  });

  let divergenceCount = 0;
  let leftUpperWebHit = "";
  let leftUpperAndroidHit = "";

  for (let i = 0; i < cmds.length; i++) {
    const c = cmds[i];
    const j = javaOut[i];
    if (c.op === "init") {
      if (Math.abs(j.stickRadius - pad.stickRadius) > EPS * Math.max(1, pad.stickRadius)) {
        divergenceCount++;
        console.error(`Frame ${i} init stickRadius mismatch: java=${j.stickRadius} web=${pad.stickRadius}`);
      }
      continue;
    }
    if (c.op === "hit") {
      const wHit = web.P18Layout.pick(pad, { x: c.x, y: c.y });
      if (c.x === 120 && c.y === 80) {
        leftUpperWebHit = wHit;
        leftUpperAndroidHit = j.hitRole;
      }
      if (wHit !== j.hitRole) {
        divergenceCount++;
        console.error(`Frame ${i} hit(${c.x},${c.y}) mismatch: java=${j.hitRole} web=${wHit}`);
      }
      continue;
    }

    let wOk = true;
    let wRole = "none";
    if (c.op === "down") {
      wOk = gestures.begin(c.id, { x: c.x, y: c.y }, c.t);
      wRole = wOk && gestures.active.has(c.id) ? gestures.active.get(c.id).key : "none";
    } else if (c.op === "move") {
      wOk = gestures.move(c.id, { x: c.x, y: c.y }, c.t);
      wRole = wOk && gestures.active.has(c.id) ? gestures.active.get(c.id).key : "none";
    } else if (c.op === "up") {
      wOk = gestures.end(c.id, { x: c.x, y: c.y }, c.t, false);
      wRole = "none";
    } else if (c.op === "cancel") {
      gestures.reset(c.t);
      wOk = true;
      wRole = "none";
    } else if (c.op === "sprinting") {
      wOk = true;
      wRole = "none";
    }

    const wSprinting = gestures.sprinting(c.t);
    const wMask = activeMaskOf(gestures);

    if (wOk !== j.ok) {
      divergenceCount++;
      console.error(`Frame ${i} (${c.op}) ok mismatch: java=${j.ok} web=${wOk}`);
    }
    if (wRole !== j.hitRole) {
      divergenceCount++;
      console.error(`Frame ${i} (${c.op}) hitRole mismatch: java=${j.hitRole} web=${wRole}`);
    }
    if (Math.abs(webMoveX - j.motionX) > EPS) {
      divergenceCount++;
      console.error(`Frame ${i} (${c.op}) motionX mismatch: java=${j.motionX} web=${webMoveX}`);
    }
    if (Math.abs(webMoveZ - j.motionZ) > EPS) {
      divergenceCount++;
      console.error(`Frame ${i} (${c.op}) motionZ mismatch: java=${j.motionZ} web=${webMoveZ}`);
    }
    if (wSprinting !== j.sprinting) {
      divergenceCount++;
      console.error(`Frame ${i} (${c.op}) sprinting mismatch: java=${j.sprinting} web=${wSprinting}`);
    }
    if (wMask !== j.activeMask) {
      divergenceCount++;
      console.error(`Frame ${i} (${c.op}) activeMask mismatch: java=${j.activeMask} web=${wMask}`);
    }
  }

  // 6. Negative & >500ms Stale Receipt Verification on Both Android and Web
  // Android: press skill 0, release to emit serial, test accept(-500), accept(t+501), revival accept(t+200)
  const androidPosOut = runJavaCommands(classesDir, [
    { op: "init", left: EDGE, top: EDGE, right: W - EDGE, bottom: H - EDGE },
    { op: "skill_pos", slot: 0 }
  ]);
  const s0 = androidPosOut[1];
  const androidReceiptOut = runJavaCommands(classesDir, [
    { op: "init", left: EDGE, top: EDGE, right: W - EDGE, bottom: H - EDGE },
    { op: "down", id: 1, x: s0.x, y: s0.y, t: 1000 },
    { op: "up", id: 1, x: s0.x, y: s0.y, t: 1020 },
    { op: "accept", slot: 0, serial: 1, t: -500 },
    { op: "accept", slot: 0, serial: 1, t: 1521 },
    { op: "accept", slot: 0, serial: 1, t: 1200 }
  ]);
  const staleNegativeAndroid = androidReceiptOut[3].accepted;
  const staleExpiredAndroid = androidReceiptOut[4].accepted;
  const staleRevivedAndroid = androidReceiptOut[5].accepted;

  // Web: press attack at t=1000, test accept(-500), accept(1501), revival accept(1200), tick(1501)
  const webRecEvents = [];
  const webRec = new web.P18Gestures(pad, e => webRecEvents.push(e));
  assert.equal(webRec.begin(1, pad.buttons.attack, 1000), true);
  const atkSerial = webRecEvents.at(-1).serial;
  const staleNegativeWeb = webRec.accept(atkSerial, -500);
  const staleExpiredWeb = webRec.accept(atkSerial, 1501);
  const staleRevivedWeb = webRec.accept(atkSerial, 1200);
  webRec.tick(1501);
  const staleTickAttackCount = webRecEvents.filter(e => e.kind === "attack").length;

  // Also test stale tick after valid accept(1300) when tick arrives late (>500ms)
  const webLateEvents = [];
  const webLate = new web.P18Gestures(pad, e => webLateEvents.push(e));
  assert.equal(webLate.begin(1, pad.buttons.attack, 2000), true);
  const lateSerial = webLateEvents.at(-1).serial;
  assert.equal(webLate.accept(lateSerial, 2300, 2000), true);
  assert.equal(webLate.tick(2501), false);
  assert.equal(webLateEvents.filter(e => e.kind === "attack").length, 1);

  if (staleNegativeAndroid !== staleNegativeWeb || staleNegativeWeb !== false) {
    divergenceCount++;
  }
  if (staleExpiredAndroid !== staleExpiredWeb || staleExpiredWeb !== false) {
    divergenceCount++;
  }
  if (staleRevivedAndroid !== staleRevivedWeb || staleRevivedWeb !== false) {
    divergenceCount++;
  }

  return {
    leftUpperWebHit,
    leftUpperAndroidHit,
    divergenceCount,
    staleNegativeWeb,
    staleNegativeAndroid,
    staleExpiredWeb,
    staleExpiredAndroid,
    staleRevivedWeb,
    staleRevivedAndroid,
    staleTickAttackCount,
    framesCompared: cmds.length
  };
}

function runPracticeLifecycleAndLostUpTest() {
  let fakeNow = 1000;
  let nextTimerId = 1;
  const timers = new Map();
  let nextRafId = 1;
  const rafs = new Map();
  const capturedPointers = new Set();

  function makeElement(id, extra = {}) {
    const listeners = new Map();
    const attrs = new Map();
    const children = [];
    const el = Object.assign(
      {
        id,
        dataset: {},
        textContent: "",
        value: "2",
        checked: false,
        clientWidth: 780,
        clientHeight: 400,
        children,
        get firstChild() {
          return children.length ? children[0] : null;
        },
        appendChild(child) {
          children.push(child);
          return child;
        },
        removeChild(child) {
          const idx = children.indexOf(child);
          if (idx >= 0) {
            children.splice(idx, 1);
          }
          return child;
        },
        setAttribute(k, v) {
          attrs.set(k, String(v));
        },
        getAttribute(k) {
          return attrs.get(k) ?? null;
        },
        addEventListener(name, fn) {
          if (!listeners.has(name)) {
            listeners.set(name, []);
          }
          listeners.get(name).push(fn);
        },
        removeEventListener(name, fn) {
          const arr = listeners.get(name);
          if (arr) {
            const idx = arr.indexOf(fn);
            if (idx >= 0) {
              arr.splice(idx, 1);
            }
          }
        },
        dispatch(name, event = {}) {
          for (const fn of listeners.get(name) || []) {
            fn(event);
          }
        },
        getBoundingClientRect() {
          return { left: 0, top: 0, width: el.clientWidth, height: el.clientHeight };
        },
        setPointerCapture(pid) {
          capturedPointers.add(pid);
        },
        hasPointerCapture(pid) {
          return capturedPointers.has(pid);
        },
        releasePointerCapture(pid) {
          capturedPointers.delete(pid);
        }
      },
      extra
    );
    return el;
  }

  const baseG = makeElement("base");
  const targetsG = makeElement("targets");
  const cursorG = makeElement("cursor");
  const pad = makeElement("pad", {
    querySelector(sel) {
      if (sel === "#base") return baseG;
      if (sel === "#targets") return targetsG;
      if (sel === "#cursor") return cursorG;
      return null;
    }
  });
  const elements = new Map([
    ["pad", pad],
    ["fingers", makeElement("fingers", { value: "2" })],
    ["left", makeElement("left", { checked: false })],
    ["haptic", makeElement("haptic", { checked: false })],
    ["edit", makeElement("edit")],
    ["defaults", makeElement("defaults")],
    ["gyro", makeElement("gyro")],
    ["feed", makeElement("feed")],
    ["axes", makeElement("axes")]
  ]);

  const docListeners = new Map();
  const winListeners = new Map();
  const storage = new Map();

  const documentMock = {
    hidden: false,
    getElementById(id) {
      return elements.get(id) || null;
    },
    createElementNS(_ns, tag) {
      return makeElement(tag);
    },
    addEventListener(name, fn) {
      if (!docListeners.has(name)) docListeners.set(name, []);
      docListeners.get(name).push(fn);
    },
    dispatch(name, ev = {}) {
      for (const fn of docListeners.get(name) || []) fn(ev);
    }
  };

  const windowMock = {
    PointerEvent: function PointerEvent() {},
    addEventListener(name, fn) {
      if (!winListeners.has(name)) winListeners.set(name, []);
      winListeners.get(name).push(fn);
    },
    removeEventListener(name, fn) {
      const arr = winListeners.get(name);
      if (arr) {
        const idx = arr.indexOf(fn);
        if (idx >= 0) arr.splice(idx, 1);
      }
    },
    dispatch(name, ev = {}) {
      for (const fn of winListeners.get(name) || []) fn(ev);
    }
  };
  windowMock.parent = windowMock;

  const scope = {
    window: windowMock,
    document: documentMock,
    performance: { now: () => fakeNow },
    navigator: {},
    location: { origin: "https://p18.invalid" },
    localStorage: {
      getItem: k => (storage.has(k) ? storage.get(k) : null),
      setItem: (k, v) => storage.set(k, String(v))
    },
    setTimeout(fn, ms) {
      const id = nextTimerId++;
      timers.set(id, { fn, at: fakeNow + ms });
      return id;
    },
    clearTimeout(id) {
      timers.delete(id);
    },
    requestAnimationFrame(fn) {
      const id = nextRafId++;
      rafs.set(id, fn);
      return id;
    },
    cancelAnimationFrame(id) {
      rafs.delete(id);
    }
  };

  for (const name of ["layout.js", "gestures.js", "paint.js", "practice.js"]) {
    runInNewContext(readFileSync(join(HERE, name), "utf8"), scope);
  }

  function flushRaf() {
    const callbacks = [...rafs.values()];
    rafs.clear();
    for (const fn of callbacks) fn(fakeNow);
  }

  // 1. Upper-left stick drag upward -> positive Z readout and upward SVG motion
  fakeNow = 1000;
  pad.dispatch("pointerdown", { button: 0, pointerId: 1, clientX: 120, clientY: 80 });
  assert.equal(capturedPointers.has(1), true, "upper-left down should capture pointer");
  fakeNow = 1050;
  pad.dispatch("pointermove", { pointerId: 1, clientX: 120, clientY: 30 });
  const axesText = elements.get("axes").textContent;
  const [, zStr] = axesText.replace("移动 ", "").split(",");
  assert.ok(Number(zStr) > 0.9, `expected upward positive z in axes readout, got: ${axesText}`);
  flushRaf();
  const actor1 = cursorG.children.find(n => n.getAttribute("data-actor") === "practice");
  const cy1 = Number(actor1.getAttribute("cy"));
  fakeNow = 1250;
  flushRaf();
  const actor2 = cursorG.children.find(n => n.getAttribute("data-actor") === "practice");
  const cy2 = Number(actor2.getAttribute("cy"));
  assert.ok(cy2 < cy1, `expected upward visual movement (cy2 < cy1), got cy1=${cy1}, cy2=${cy2}`);

  // 2. window blur clears active pointers & captures
  fakeNow = 1300;
  windowMock.dispatch("blur");
  assert.equal(capturedPointers.size, 0, "blur must release all pointer captures");
  assert.equal(elements.get("axes").textContent, "移动 0.00,0.00");

  // 3. visibilitychange (hidden=true) clears active pointers & attack timers
  const attackBtn = scope.window.P18Layout.make(780, 400, 2, false).buttons.attack;
  fakeNow = 1400;
  pad.dispatch("pointerdown", { button: 0, pointerId: 2, clientX: attackBtn.x, clientY: attackBtn.y });
  assert.equal(capturedPointers.has(2), true);
  assert.ok(timers.size >= 1, "attack repeat timer should be scheduled");
  documentMock.hidden = true;
  fakeNow = 1420;
  documentMock.dispatch("visibilitychange");
  assert.equal(capturedPointers.size, 0, "visibilitychange(hidden) must release pointer captures");
  assert.equal(timers.size, 0, "visibilitychange(hidden) must clear repeat timers");
  documentMock.hidden = false;

  // 4. resizePad clears held pointers when dimensions change
  fakeNow = 1500;
  pad.dispatch("pointerdown", { button: 0, pointerId: 3, clientX: 120, clientY: 80 });
  assert.equal(capturedPointers.has(3), true);
  pad.clientWidth = 820;
  fakeNow = 1520;
  windowMock.dispatch("resize");
  assert.equal(capturedPointers.size, 0, "resizePad must clear active pointers on size change");
  pad.clientWidth = 780;
  fakeNow = 1540;
  windowMock.dispatch("resize");

  // 5. lostpointercapture clears pointer
  fakeNow = 1600;
  pad.dispatch("pointerdown", { button: 0, pointerId: 4, clientX: 120, clientY: 80 });
  assert.equal(capturedPointers.has(4), true);
  fakeNow = 1620;
  pad.dispatch("lostpointercapture", { pointerId: 4, clientX: 120, clientY: 80 });
  // After cancel, pointer is no longer active; re-pressing with same ID must succeed
  fakeNow = 1640;
  pad.dispatch("pointerdown", { button: 0, pointerId: 4, clientX: 120, clientY: 80 });
  assert.equal(capturedPointers.has(4), true);
  fakeNow = 1660;
  pad.dispatch("pointerup", { pointerId: 4, clientX: 120, clientY: 80 });
  capturedPointers.delete(4);

  // 6. 100 consecutive lost-up re-presses with the SAME pointerId -> 0 lockouts, 0 ghosts
  let lockouts = 0;
  for (let i = 0; i < 100; i++) {
    fakeNow += 20;
    capturedPointers.delete(7);
    pad.dispatch("pointerdown", { button: 0, pointerId: 7, clientX: 120, clientY: 80 });
    if (!capturedPointers.has(7)) {
      lockouts++;
    }
    fakeNow += 10;
    pad.dispatch("pointermove", { pointerId: 7, clientX: 120, clientY: 50 });
  }
  fakeNow += 20;
  pad.dispatch("pointerup", { pointerId: 7, clientX: 120, clientY: 50 });
  capturedPointers.delete(7);
  windowMock.dispatch("blur");

  const ghosts = capturedPointers.size;
  return { lockouts, ghosts };
}

function runJsStress1000Rounds(rounds = 1000, seed = 175) {
  const web = loadWebCore();
  const pad = web.P18Layout.make(780, 400, 2, false);
  const gestures = new web.P18Gestures(pad, () => {});
  const rng = mulberry32(seed);
  const timingsNs = [];
  let ghosts = 0;
  let lockouts = 0;
  let now = 1000;

  const btnCoords = [
    pad.buttons.attack,
    pad.buttons.dodge,
    pad.buttons.guard
  ];

  for (let r = 0; r < rounds; r++) {
    gestures.reset(now);
    const pts = [
      { x: 40 + rng() * 300, y: 40 + rng() * 300 }, // stick
      { x: 440 + rng() * 80, y: 40 + rng() * 120 }, // camera
      btnCoords[0],
      btnCoords[1],
      btnCoords[2]
    ];

    for (let f = 0; f < 5; f++) {
      now += 4;
      const t0 = process.hrtime.bigint();
      const ok = gestures.begin(f, pts[f], now);
      const dt = Number(process.hrtime.bigint() - t0);
      timingsNs.push(dt);
      if (!ok) lockouts++;
    }

    for (let step = 0; step < 3; step++) {
      now += 16;
      for (let f = 0; f < 5; f++) {
        const pt = {
          x: pts[f].x + (rng() - 0.5) * 80,
          y: pts[f].y + (rng() - 0.5) * 80
        };
        const t0 = process.hrtime.bigint();
        const ok = gestures.move(f, pt, now);
        const dt = Number(process.hrtime.bigint() - t0);
        timingsNs.push(dt);
        if (!ok) lockouts++;
      }
    }

    if (rng() < 0.4) {
      now += 8;
      const t0 = process.hrtime.bigint();
      gestures.reset(now);
      const dt = Number(process.hrtime.bigint() - t0);
      timingsNs.push(dt);
    } else {
      for (let f = 4; f >= 0; f--) {
        now += 4;
        const t0 = process.hrtime.bigint();
        const ok = gestures.end(f, pts[f], now, false);
        const dt = Number(process.hrtime.bigint() - t0);
        timingsNs.push(dt);
        if (!ok) lockouts++;
      }
    }

    if (gestures.active.size !== 0 || gestures.owners.size !== 0 || gestures.sprinting(now)) {
      ghosts++;
    }

    // Fresh probe after round
    now += 10;
    const probeDown = gestures.begin(0, { x: 120, y: 80 }, now);
    if (!probeDown || gestures.active.get(0)?.key !== "stick") {
      lockouts++;
    }
    now += 4;
    const probeUp = gestures.end(0, { x: 120, y: 80 }, now, false);
    if (!probeUp || gestures.active.size !== 0) {
      ghosts++;
    }
  }

  timingsNs.sort((a, b) => a - b);
  const p99Ns = timingsNs[Math.floor((timingsNs.length * 99 - 1) / 100)];
  return {
    rounds,
    frames: timingsNs.length,
    ghosts,
    lockouts,
    p99Ms: p99Ns / 1e6
  };
}

const workDir = mkdtempSync(join(tmpdir(), "l175-touch-replay-"));
try {
  compileAndroidRunner(workDir);

  const golden = runGoldenCrossPlatformReplay(workDir);
  const practice = runPracticeLifecycleAndLostUpTest();
  const javaStressOut = runJavaCommands(workDir, [
    { op: "init", left: 12, top: 12, right: 768, bottom: 388 },
    { op: "stress", rounds: 1000, seed: 175 }
  ])[1];
  const jsStress = runJsStress1000Rounds(1000, 175);

  const javaP99Ms = javaStressOut.p99Ns / 1e6;
  const totalGhosts = practice.ghosts + javaStressOut.ghosts + jsStress.ghosts;
  const totalLockouts = practice.lockouts + javaStressOut.lockouts + jsStress.lockouts;

  console.log(`CROSS_PLATFORM_LEFT_UPPER_WEB_HIT=${golden.leftUpperWebHit}`);
  console.log(`CROSS_PLATFORM_LEFT_UPPER_ANDROID_HIT=${golden.leftUpperAndroidHit}`);
  console.log(`GOLDEN_FRAMES_COMPARED=${golden.framesCompared}`);
  console.log(`DIVERGENCE_COUNT=${golden.divergenceCount}`);
  console.log(`STALE_NEGATIVE_ACCEPT_WEB=${golden.staleNegativeWeb}`);
  console.log(`STALE_NEGATIVE_ACCEPT_ANDROID=${golden.staleNegativeAndroid}`);
  console.log(`STALE_EXPIRED_ACCEPT_WEB=${golden.staleExpiredWeb}`);
  console.log(`STALE_EXPIRED_ACCEPT_ANDROID=${golden.staleExpiredAndroid}`);
  console.log(`STALE_TICK_ATTACK_COUNT=${golden.staleTickAttackCount}`);
  console.log(`GHOSTS=${totalGhosts}`);
  console.log(`LOCKOUTS=${totalLockouts}`);
  console.log(`JAVA_STRESS_ROUNDS=${javaStressOut.rounds}`);
  console.log(`JS_STRESS_ROUNDS=${jsStress.rounds}`);
  console.log(`JAVA_DISPATCH_P99_MS=${javaP99Ms.toFixed(4)}`);
  console.log(`JS_DISPATCH_P99_MS=${jsStress.p99Ms.toFixed(4)}`);

  assert.equal(golden.leftUpperWebHit, "stick", "Web upper-left must hit stick");
  assert.equal(golden.leftUpperAndroidHit, "stick", "Android upper-left must hit stick");
  assert.equal(golden.divergenceCount, 0, "Cross-platform golden replay must have 0 divergences");
  assert.equal(golden.staleNegativeWeb, false, "Web must reject negative notBefore");
  assert.equal(golden.staleNegativeAndroid, false, "Android must reject negative timestamp");
  assert.equal(golden.staleExpiredWeb, false, "Web must reject >500ms stale receipt");
  assert.equal(golden.staleExpiredAndroid, false, "Android must reject >500ms stale receipt");
  assert.equal(golden.staleTickAttackCount, 1, "Web must not repeat stale expired attack on tick");
  assert.equal(totalGhosts, 0, "Zero ghost pointers allowed across practice/Java/JS stress");
  assert.equal(totalLockouts, 0, "Zero lockouts allowed across lost-up/Java/JS stress");
  assert.ok(javaP99Ms < P99_BUDGET_MS, `Java dispatch P99 ${javaP99Ms}ms exceeded ${P99_BUDGET_MS}ms`);
  assert.ok(jsStress.p99Ms < P99_BUDGET_MS, `JS dispatch P99 ${jsStress.p99Ms}ms exceeded ${P99_BUDGET_MS}ms`);

  console.log("L175 cross-platform touch replay & 1,000-round stress gate: PASS");
} finally {
  rmSync(workDir, { recursive: true, force: true });
}
