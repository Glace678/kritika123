/* 【模块职责】用回环工坊中的真实 Java 道场控制玩家、显示标记和教学反馈。
 * 【上下游】触屏或键盘输入只产生白名单教学指令；GET 快照读取服务器独立时钟。
 * 【不变量】输入丢焦要松开，浏览器不决定伤害或推进战斗；默认不发声。
 * 【修改指南】手势改变前检查组合按键和指针取消，不往界面插入原始 HTML。 */
import { draw, Cues } from "./paint.js";
import { HeldDelivery, reply } from "./held_delivery.js";
import { performanceHud } from "./perf_hud.js";
const el = (id) => document.getElementById(id);
const canvas = el("arena"),
  cues = new Cues(),
  held = new Map(),
  guardSources = new Set(),
  buttonOwners = new Set();
let room = null,
  enabled = false,
  sound = false,
  opening = false,
  epoch = 0,
  lastWalkX = 0, lastWalkZ = 0,
  lastCue = "",
  pending = Promise.resolve(), activeControl = null, activeState = null;
const perf = performanceHud(canvas, draw);
const heldDelivery = new HeldDelivery();
const arrows = {
  ArrowUp: [0, -1],
  KeyW: [0, -1],
  ArrowLeft: [-1, 0],
  KeyA: [-1, 0],
  ArrowDown: [0, 1],
  KeyS: [0, 1],
  ArrowRight: [1, 0],
  KeyD: [1, 0]
};
const reasons = {
  authored_hit: "教学命中",
  dodge: "闪避成功",
  guard: "格挡成功",
  left_marked_area: "已离开标记",
  outside_distance: "距离不足",
  occluded: "墙体阻挡",
  unverified_stock_window_no_damage: "无原版帧证据：不扣血",
  authored_guard_break: "打断成功",
  down: "本轮教学结束"
};
function send(data) {
  const lesson = epoch;
  const job = () => {
    if (lesson !== epoch) {
      return { accepted: false };
    }
    const request = new AbortController();
    activeControl = request;
    return reply("control", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(data),
      signal: request.signal
    }).finally(() => {
      if (activeControl === request) {
        activeControl = null;
      }
    });
  };
  // Each caller reports its own error only if its lesson is still current.
  pending = pending.then(job, job);
  return pending;
}
// Text/attribute assignments still invalidate the live DOM when the value is unchanged.
function showText(id, text) {
  const node = el(id);
  if (node.textContent !== text) {
    node.textContent = text;
  }
}
function stamp(name, value) {
  const text = String(value);
  if (canvas.dataset[name] !== text) {
    canvas.dataset[name] = text;
  }
}
function report(err) {
  showText("status", String(err.message || "回环工坊未响应"));
}
function reportCurrent(version, error) {
  if (version === epoch) {
    report(error);
  }
}
function input(data, guardTransition = false, retryTicket = null) {
  if (!room) {
    return;
  }
  const ticket = retryTicket ?? heldDelivery.track(data);
  const at = performance.now(), requestEpoch = epoch;
  const observedAtDispatch = guardTransition ? perf.guardObservation() : null;
  send(data).then((result) => {
    if (epoch !== requestEpoch) {
      return;
    }
    heldDelivery.complete(ticket);
    if (guardTransition && result.accepted !== false) {
      perf.guard(data.on, at, performance.now(), observedAtDispatch);
    }
    if (result.accepted === false) {
      el("cue").textContent = "当前动作未受理：等前摇、距离或冷却允许再试。";
    }
  }, (error) => {
    if (epoch === requestEpoch) {
      heldDelivery.failed(ticket, error.status, performance.now());
      report(error);
    }
  });
}
function render(r, stateRequestedAt = performance.now()) {
  room = r;
  stamp("mode", r.mode);
  stamp("level", r.level);
  showText("hp", "教学 HP · " + r.practice_player_hp);
  showText("tick", "第 " + r.tick + " 拍");
  showText("clock", "20 Hz · 错过 " + String(r.missed_wall_slots || 0) + " 个时隙");
  const wall = el("wall"), checked = Boolean(r.wall);
  if (wall.checked !== checked) {
    wall.checked = checked;
  }
  stamp("wall", r.wall);
  const guard = el("guard"), pressed = String(r.player_guard);
  if (guard.getAttribute("aria-pressed") !== pressed) {
    guard.setAttribute("aria-pressed", pressed);
  }
  stamp("playerX", r.player_position[0]);
  stamp("playerZ", r.player_position[2]);
  stamp("playerGuard", r.player_guard);
  stamp("playerHp", r.practice_player_hp);
  perf.submit(r, stateRequestedAt);
  cues.recent(r, sound);
  stamp("chimes", cues.played);
  const e = r.events[r.events.length - 1];
  if (!e) {
    return;
  }
  const key = e.serial + ":" + e.tick + ":" + e.kind;
  if (lastCue === key) {
    return;
  }
  lastCue = key;
  if (e.kind === "telegraph") {
    el("cue").textContent = "⚠ " + e.serial + " 号抬手；到第 " + e.due + " 拍才判定。";
  } else {
    el("cue").textContent = (reasons[e.why] || e.why) + " · " + e.hp_before + " → " + e.hp_after;
  }
  stamp("lastOutcome", e.why);
  for (let index = r.events.length - 1; index >= 0; index--) {
    const prior = r.events[index];
    if (prior.kind !== "telegraph") {
      stamp("lastResolved", prior.why);
      break;
    }
  }
}
async function poll() {
  if (opening) {
    return;
  }
  const version = epoch, stateRequestedAt = performance.now();
  const request = new AbortController();
  activeState = request;
  try {
    const d = await reply("state", { signal: request.signal });
    if (version !== epoch) {
      return;
    }
    enabled = Boolean(d.enabled);
    const button = el("begin"), disabled = !enabled;
    if (button.disabled !== disabled) {
      button.disabled = disabled;
    }
    if (!enabled) {
      if (room) {
        resetRoom();
      }
      showText("status", "静态说明可读。启动工坊时传入 --p18-dojo 和本地已核验构建，才会运行教学房。");
      return;
    }
    if (d.room) {
      render(d.room, stateRequestedAt);
      heldDelivery.retry(performance.now(), (ticket) => input(ticket.command, false, ticket));
      showText("status", "已连接私有道场。观察模式不会扣血，教学模式只改本房 HP。");
    } else {
      if (room) {
        resetRoom();
      }
      showText("status", "道场已就绪，选好等级后开始新课。");
    }
  } catch (error) {
    reportCurrent(version, error);
  } finally {
    if (activeState === request) {
      activeState = null;
    }
  }
}
async function loop() {
  if (!document.hidden) {
    await poll();
  }
  window.setTimeout(loop, 90);
}
function direction() {
  let west = 0, east = 0, north = 0, south = 0;
  for (const [x, z] of held.values()) {
    west = Math.min(west, x);
    east = Math.max(east, x);
    north = Math.min(north, z);
    south = Math.max(south, z);
  }
  // Keyboard aliases and touch are owners of directions, not extra votes for the same side.
  const x = west + east, z = north + south;
  if (x === lastWalkX && z === lastWalkZ) {
    return;
  }
  lastWalkX = x;
  lastWalkZ = z;
  input({ op: "walk", x, z });
}
function move(source, vector) {
  if (vector) {
    held.set(source, vector);
  } else if (!held.delete(source)) {
    return;
  }
  direction();
}
function guard(source, pressed) {
  const wasPressed = guardSources.size > 0;
  if (pressed) {
    guardSources.add(source);
  } else {
    guardSources.delete(source);
  }
  const isPressed = guardSources.size > 0;
  if (wasPressed !== isPressed) {
    input({ op: "guard", on: isPressed }, true);
  }
}
function release() {
  buttonOwners.clear();
  const heldGuard = guardSources.size > 0;
  guardSources.clear();
  held.clear();
  if (!room) {
    return;
  }
  direction();
  if (heldGuard) {
    input({ op: "guard", on: false }, true);
  }
}
function resetRoom() {
  epoch++;
  // A superseded request must not hold the new lesson behind its old network deadline.
  activeControl?.abort();
  activeState?.abort();
  perf.newLesson();
  heldDelivery.clear();
  buttonOwners.clear();
  room = null;
  lastWalkX = 0;
  lastWalkZ = 0;
  held.clear();
  guardSources.clear();
  lastCue = "";
  cues.reset();
  for (const field of ["mode", "level", "wall", "playerX", "playerZ", "playerGuard", "playerHp",
    "chimes", "lastOutcome", "lastResolved", "lastRingTick"]) {
    delete canvas.dataset[field];
  }
  canvas.getContext("2d").clearRect(0, 0, canvas.width, canvas.height);
  el("guard").setAttribute("aria-pressed", "false");
  el("wall").checked = false;
  showText("hp", "教学 HP · —");
  showText("tick", "第 0 拍");
  showText("clock", "20 Hz / 本机");
  showText("cue", "金色虚线圈出现后可以离开、格挡或打断。");
  return epoch;
}
async function begin() {
  if (!enabled) {
    return;
  }
  const version = resetRoom();
  opening = true;
  const payload = {
    op: "lesson",
    level: Number(el("level").value),
    mode: el("mode").value,
    group: el("group").value
  };
  try {
    const result = await send(payload);
    if (version === epoch) {
      render(result.accepted);
      el("cue").textContent = "本轮已开始。观察编号和金色预警圈。";
    }
  } catch (error) {
    reportCurrent(version, error);
  } finally {
    if (version === epoch) {
      opening = false;
    }
  }
}
function buttonKeys(node, start, finish) {
  const activation = ["Space", "Enter"];
  node.addEventListener("keydown", (e) => {
    if (!room || e.altKey || e.ctrlKey || e.metaKey || !activation.includes(e.code)) {
      return;
    }
    e.preventDefault();
    if (!e.repeat) {
      start(e.code);
    }
  });
  node.addEventListener("keyup", (e) => {
    if (finish(e.code)) {
      e.preventDefault();
    }
  });
  node.addEventListener("blur", () => activation.forEach(finish));
}
function tapButton(node, down, up) {
  const prefix = "button:" + (node.id || node.dataset.walk) + ":";
  function start(source) {
    const owner = prefix + source;
    if (!buttonOwners.has(owner)) {
      buttonOwners.add(owner);
      down(owner);
    }
  }
  function finish(source) {
    const owner = prefix + source;
    if (!buttonOwners.delete(owner)) {
      return false;
    }
    up(owner);
    return true;
  }
  node.addEventListener("pointerdown", (e) => {
    if (room) {
      e.preventDefault();
      node.setPointerCapture(e.pointerId);
      start(e.pointerId);
    }
  });
  for (const event of ["pointerup", "pointercancel", "lostpointercapture"]) {
    node.addEventListener(event, (e) => finish(e.pointerId));
  }
  buttonKeys(node, start, finish);
}
function manual() {
  for (const node of document.querySelectorAll("[data-walk]")) {
    const v = node.dataset.walk.split(",").map(Number);
    tapButton(
      node,
      (id) => move("touch" + id, v),
      (id) => move("touch" + id, null)
    );
  }
  tapButton(
    el("guard"),
    (id) => guard("pointer:" + id, true),
    (id) => guard("pointer:" + id, false)
  );
  el("left").onclick = () => input({ op: "dodge", side: "left" });
  el("right").onclick = () => input({ op: "dodge", side: "right" });
  el("counter").onclick = counter;
  el("wall").onchange = () => input({ op: "wall", on: el("wall").checked });
}
function counter() {
  if (!room) {
    return;
  }
  const marked = room.npcs.find((m) => m.warning_due_tick >= room.tick);
  input({ op: "counter", serial: marked ? marked.serial : 1 });
}
function keyboard(e, isDown) {
  if (!room) {
    return;
  }
  const code = e.code;
  const editing = /^(SELECT|INPUT|TEXTAREA)$/.test(e.target.tagName) || e.target.isContentEditable;
  const ownedRelease = !isDown && (held.has(code) || (code === "KeyG" && guardSources.has("keyboard")));
  const shortcut = e.altKey || e.ctrlKey || e.metaKey;
  if ((editing || shortcut) && !ownedRelease) {
    return;
  }
  if (code === "Space" && e.target.closest?.("button,summary,a[href],[role=button]")) {
    return; // the focused control owns its keyboard activation, not the room's counter action
  }
  const movement = arrows[code];
  if (!movement && !["KeyG", "KeyQ", "KeyE", "Space"].includes(code)) {
    return;
  }
  if (!editing && !shortcut) {
    e.preventDefault();
  }
  if (e.repeat) {
    return;
  }
  if (movement) {
    move(code, isDown ? movement : null);
    return;
  }
  if (code === "KeyG") {
    guard("keyboard", isDown);
    return;
  }
  if (!isDown) {
    return;
  }
  if (code === "Space") {
    counter();
  } else {
    input({ op: "dodge", side: code === "KeyQ" ? "left" : "right" });
  }
}
async function audio() {
  let next;
  try {
    next = await cues.toggle();
  } catch (error) {
    next = false;
    report(error);
  }
  if (next === null) {
    return;
  }
  sound = next;
  el("sound").setAttribute("aria-pressed", String(next));
  el("sound").textContent = next ? "关闭提示音" : "开启提示音";
}
el("begin").onclick = begin;
el("sound").onclick = audio;
manual();
window.addEventListener("keydown", (e) => keyboard(e, true));
window.addEventListener("keyup", (e) => keyboard(e, false));
window.addEventListener("blur", release);
document.addEventListener("visibilitychange", () => {
  if (document.hidden) {
    release();
  }
});
loop();
