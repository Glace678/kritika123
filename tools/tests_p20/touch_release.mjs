// 【职责】在实际移动端手势状态机中核实镜像键区、系统边缘与取消语义。
// 【上下游】纯本地 DOM 全局的两个正式模块；检查事件清单，不访问网络或玩家。
// 【不变量】已取消攻击的旧回执不能续发，拖出安全区不触发技能/觉醒。
// 【复核】node tools/tests_p20/touch_release.mjs；真机触摸/发热/帧预算另记。
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { runInNewContext } from "node:vm";
const base = new URL("../../cross_platform_runtimes/mobile/touch_practice/", import.meta.url);
const scope = { window: {} };
for (const name of ["layout.js", "gestures.js"]) {
  runInNewContext(readFileSync(new URL(name, base), "utf8"), scope);
}
const layout = scope.window.P18Layout;

function check(fingers, left) {
  const pad = layout.make(780, 400, fingers, left), events = [];
  const gestures = new scope.window.P18Gestures(pad, e => events.push(e));
  const edge = { x: left ? 779 : 1, y: 150 };
  assert.equal(gestures.begin(1, edge, 0), false);
  const ex = pad.buttons.ex, wheel = pad.buttons.wheel;
  assert.ok(gestures.begin(2, ex, 0));
  gestures.end(2, edge, 600, false);
  assert.equal(events.length, 0);
  const side = Math.sign(ex.x - pad.w * .5) || pad.positive;
  const target = { x: ex.x - 32 * side, y: ex.y };
  assert.ok(gestures.begin(3, ex, 700));
  gestures.end(3, target, 959, false);
  assert.equal(events.filter(e => e.kind === "ex").length, 0);
  assert.ok(gestures.begin(3, ex, 1000));
  gestures.end(3, target, 1260, false);
  assert.equal(events.filter(e => e.kind === "ex").length, 1);
  assert.ok(gestures.begin(4, wheel, 1300));
  gestures.end(4, edge, 1350, false);
  assert.equal(events.at(-1).kind, "skill-cancel");
  assert.ok(gestures.begin(5, pad.buttons.attack, 1400));
  const sent = events.at(-1).serial;
  gestures.reset(1410);
  assert.equal(gestures.accept(sent, 1450), false);
  gestures.tick(1500);
  assert.equal(events.filter(e => e.kind === "attack").length, 1);
}
function checkSavedLayout(fingers, left) {
  const size = [780, 400], live = layout.make(...size, fingers, left);
  const oldDodge = {...live.buttons.dodge};
  const future = {x: left ? 280 : 500, y: 180};
  assert(layout.relocate(live, "dodge", future));
  assert(layout.relocate(live, "attack", oldDodge), "the editor must accept the now-vacant position");
  const stored = point => [left ? 1 - point.x / live.w : point.x / live.w, point.y / live.h];
  const saved = {dodge: stored(future), attack: stored(oldDodge)};
  const reopened = layout.make(...size, fingers, left);
  layout.restoreButtons(reopened, saved);
  for (const key of ["attack", "dodge"]) {
    assert(Math.hypot(live.buttons[key].x - reopened.buttons[key].x,
      live.buttons[key].y - reopened.buttons[key].y) < 1e-8);
    assert.equal(layout.pick(reopened, live.buttons[key]), key);
  }
  const defaults = layout.make(...size, fingers, left);
  const conflicting = {dodge: saved.dodge, attack: saved.dodge, guard: saved.attack, lock: [0.52, 0.18]};
  layout.restoreButtons(defaults, conflicting);
  assert.equal(layout.pick(defaults, oldDodge), "dodge", "rejected moves may restore an occupied default");
  assert.equal(layout.pick(defaults, live.buttons.dodge), "camera");
  assert.equal(layout.pick(defaults, {x: left ? 0.48 * 780 : 0.52 * 780, y: 0.18 * 400}), "lock");
}

for (const fingers of [2, 3, 4]) {
  check(fingers, true);
  check(fingers, false);
  checkSavedLayout(fingers, true);
  checkSavedLayout(fingers, false);
}
console.log("touch practice: six handedness/finger presets, edge releases, cancelled acknowledgements pass");

console.log("saved button destinations and safe conflict rollback work in all six practice layouts");


function checkHostPolicy() {
  const host = new EventTarget(), select = Object.assign(new EventTarget(), { value: "" });
  const output = { dataset: {}, value: "" }, label = { textContent: "" };
  const nodes = { "tier-select": select, "host-output": output, "policy-label": label };
  const context = { window: host, document: { getElementById: id => nodes[id] }, CustomEvent };
  let frameCap = null;
  host.addEventListener("p18-frame-cap", e => {
    frameCap = e.detail;
  });
  for (const name of ["tier-data.js", "host.js"]) {
    runInNewContext(readFileSync(new URL(name, base), "utf8"), context);
  }
  function planned(facts, manual = "") {
    select.value = manual;
    host.dispatchEvent(new CustomEvent("p18-facts", { detail: facts }));
    const result = JSON.parse(output.dataset.policy);
    assert.equal(result.render_cap_hz, frameCap, "the shown frame cap must match the event");
    assert.equal(result.performance_measured, false);
    return result;
  }
  const limited = planned({ os: " Android ", soc: "Snapdragon 8 Gen 3",
    ram_mib: 2, free_mib: 1, refresh_hz: 120, thermal: " Critical ", apis: ["VULKAN1.3"] });
  assert.equal(limited.id, "T14");
  assert.equal(limited.owned_motion_cache_kib, 16, "reported tiny free RAM and critical thermal cap");
  assert.equal(limited.render_cap_hz, 30);
  assert.equal(limited.backend, "vulkan1.3");
  const invalid = planned({ os: "iOS", apple_family: 65, refresh_hz: 1001 });
  assert.equal(invalid.id, null, "out-of-contract GPU family is not evidence");
  assert.equal(invalid.render_cap_hz, 0);
  const noRefresh = planned({ os: "Android", soc: "Kirin 980", refresh_hz: 1001 });
  assert.equal(noRefresh.render_cap_hz, 0);
  if (process.argv[2]) {
    const controls = JSON.parse(readFileSync(process.argv[2], "utf8"));
    for (const { facts, manual, want } of controls) {
      const got = planned(facts, manual ?? "");
      for (const key of ["id", "backend", "render_cap_hz", "owned_motion_cache_kib"]) {
        assert.equal(
          got[key], want[key], `portable/Python policy mismatch: ${key} ${JSON.stringify(facts)} ${manual}`
        );
      }
    }
    console.log(`host policy: ${controls.length} same-source Python XML controls match exactly`);
  }
}
checkHostPolicy();
