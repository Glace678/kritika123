/* 【模块职责】接通自有面板、练习回执、视角、轴、可选原生轻触和用户模板编辑。
 * 【上下游】只读落在 SVG 自身的接触；从不向游戏、网络或同源其他窗口投递动作。
 * 【不变量】每次续发需要新的回执；失焦、缩放和模板切换先归零；静止无持续帧循环。
 * 【修改指南】300ms 是本练习室自行设定的示范节拍，不是游戏冷却；不可套入正式战斗。 */
"use strict";
{
  const $ = id => document.getElementById(id), svg = $("pad"), L = window.P18Layout, P = window.P18Paint;
  const model = { pos: { x: 0, y: 0 }, axis: { x: 0, y: 0 }, yaw: 0, pitch: 0 }, touches = new Map(), custom = {};
  const text = {
    attack: "普攻请求", dodge: "闪避请求", "guard-on": "开始格挡", "guard-off": "结束格挡",
    "skill-cancel": "已取消技能", skill: "技能请求", ex: "觉醒请求", lock: "锁敌"
  };
  let c, raf = 0, last = 0, motionAt = null, drawDelay = 0, frameCap = 0, timer = 0, editing = false;
  let port = null, gyro = false, gyroRequest = 0, gyroPending = false, gyroAt = 0, serial = 0;
  const now = () => performance.now();
  function templateKey() {
    return $("fingers").value + (svg.clientWidth > svg.clientHeight ? "h" : "v");
  }
  function restoreStorage() {
    try {
      Object.assign(custom, JSON.parse(localStorage.getItem("p18.touch.v1") || "{}"));
    } catch (error) {
      $("feed").textContent = "未读取个人模板，使用默认布局";
    }
  }
  function saveStorage() {
    try {
      localStorage.setItem("p18.touch.v1", JSON.stringify(custom));
    } catch (error) {
      $("feed").textContent = "已调整，本次会话有效";
    }
  }
  function layout() {
    const l = L.make(svg.clientWidth, svg.clientHeight, Number($("fingers").value), $("left").checked);
    L.restoreButtons(l, custom[templateKey()] || {});
    return l;
  }
  // Integrate how long the input was held, not how often the GPU painted it.
  function advanceMotion(at) {
    if (motionAt === null || document.hidden) {
      return;
    }
    const dt = (at - motionAt) / 1000;
    model.pos.x = L.cap(model.pos.x + model.axis.x * dt, -2, 2);
    model.pos.y = L.cap(model.pos.y + model.axis.y * dt, -1.2, 1.2);
    motionAt = at;
  }
  function changeAxis(x, y) {
    const at = now();
    advanceMotion(at);
    model.axis = { x, y };
    motionAt = x || y ? at : null;
  }
  function draw() {
    raf = 0;
    last = now();
    advanceMotion(last);
    P.drawState(svg, c, model);
    if (model.axis.x || model.axis.y) {
      schedule();
    }
  }
  function schedule() {
    if (raf || drawDelay) {
      return;
    }
    const interval = frameCap > 0 ? 1000 / frameCap : 0;
    const wait = interval - (now() - last);
    if (wait > 2) {
      drawDelay = setTimeout(() => {
        drawDelay = 0;
        raf = requestAnimationFrame(draw);
      }, Math.ceil(wait));
    } else {
      raf = requestAnimationFrame(draw);
    }
  }
  function setFrameCap(e) {
    const n = e.detail;
    const next = Number.isFinite(n) && n >= 1 && n <= 1000 ? n : 0;
    if (next !== frameCap) {
      // A timer scheduled for the previous thermal cap no longer owns the next draw.
      clearTimeout(drawDelay);
      cancelAnimationFrame(raf);
      drawDelay = raf = 0;
    }
    frameCap = next;
    svg.dataset.frameCap = String(next);
    schedule();
  }
  function updateLook(dx, dy) {
    model.yaw += L.cap(dx, -55, 55) * 0.018;
    model.pitch = L.cap(model.pitch + L.cap(dy, -55, 55) * 0.012, -1, 1);
    $("axes").dataset.look = [model.yaw.toFixed(3), model.pitch.toFixed(3)].join(",");
    schedule();
  }
  function haptic(kind) {
    if (!$("haptic").checked) {
      return;
    }
    const type = { dodge: "light", skill: "medium", ex: "strong" }[kind];
    if (!type) {
      return;
    }
    if (port) {
      port.postMessage(type);
      return;
    }
    const wk = window.webkit && window.webkit.messageHandlers;
    if (wk && wk.p18Touch) {
      wk.p18Touch.postMessage(type);
      return;
    }
    if (navigator.vibrate) {
      navigator.vibrate({ light: 8, medium: 12, strong: 18 }[type]);
    }
  }
  function repeat(serialIn) {
    const at = now() + 300;
    if (!c.accept(serialIn, at)) {
      return;
    }
    function wake() {
      if (c.pending !== serialIn) {
        return;
      }
      if (now() < at) {
        timer = setTimeout(wake, Math.max(1, Math.ceil(at - now())));
        return;
      }
      c.tick(now());
    }
    clearTimeout(timer);
    timer = setTimeout(wake, 301);
  }
  function accepted(e) {
    serial = e.serial;
    if (e.kind === "move") {
      changeAxis(e.x, e.y);
      $("axes").textContent = "移动 " + e.x.toFixed(2) + "," + e.y.toFixed(2);
      schedule();
      return;
    }
    if (e.kind === "look") {
      updateLook(e.x, e.y);
      return;
    }
    if (e.kind === "attack") {
      repeat(e.serial);
    }
    const extra = e.slot ? " " + e.slot : "";
    let lock = "";
    if (e.kind === "lock") {
      lock = e.enabled ? " 开" : " 关";
    }
    $("feed").textContent = text[e.kind] + extra + lock + " · " + serial;
    $("feed").dataset.last = e.kind;
    $("feed").dataset.detail = JSON.stringify(e);
    haptic(e.kind);
    schedule();
  }
  function clearAttackTimer() {
    clearTimeout(timer);
    timer = 0;
  }
  function hasCapture(id) {
    try {
      return Boolean(svg.hasPointerCapture && svg.hasPointerCapture(id));
    } catch (error) {
      return false;
    }
  }
  function releaseCapture(id) {
    try {
      if (svg.hasPointerCapture && svg.hasPointerCapture(id)) {
        svg.releasePointerCapture(id);
      }
      return true;
    } catch (error) {
      return false;
    }
  }
  function reset() {
    const held = c ? [...new Set([...c.active.keys(), ...touches.keys()])] : [];
    if (c) {
      c.reset(now());
    }
    touches.clear();
    clearAttackTimer();
    if (window.PointerEvent) {
      for (const id of held) {
        releaseCapture(id);
      }
    }
    if (c) {
      schedule();
    }
  }
  function rebuild() {
    reset();
    const l = layout();
    if (c) {
      c.layout = l;
    } else {
      c = new window.P18Gestures(l, accepted);
    }
    P.drawLayout(svg, l);
    schedule();
  }
  // Window and ResizeObserver notifications may describe the same rendered pad.
  // Keep held input unless the pad geometry actually changed.
  function resizePad() {
    if (c.layout.w !== svg.clientWidth || c.layout.h !== svg.clientHeight) {
      rebuild();
    }
  }
  function position(x, y) {
    const r = svg.getBoundingClientRect();
    return { x: x - r.left, y: y - r.top };
  }
  function begin(id, p) {
    if (!editing) {
      const key = L.pick(c.layout, p);
      const ownerId = c.owners.get(key);
      if (window.PointerEvent && ownerId !== undefined && ownerId !== id && !hasCapture(ownerId)) {
        c.reclaimOwner(key, now());
      }
      return c.begin(id, p, now());
    }
    touches.delete(id);
    const k = L.pick(c.layout, p);
    if (!Object.prototype.hasOwnProperty.call(c.layout.buttons, k)
        || Array.from(touches.values()).includes(k)) {
      return false;
    }
    touches.set(id, k);
    return true;
  }
  function finishEdit(id, p, cancel) {
    const k = touches.get(id);
    touches.delete(id);
    if (!k || cancel) {
      return;
    }
    const l = c.layout;
    if (!L.relocate(l, k, p)) {
      $("feed").textContent = "位置已保留：目标过近或靠近边缘";
      return;
    }
    const name = templateKey(),
      v = custom[name] || {};
    v[k] = [l.left ? 1 - p.x / l.w : p.x / l.w, p.y / l.h];
    custom[name] = v;
    $("feed").textContent = "已调整 " + L.names[k];
    saveStorage();
    P.drawLayout(svg, l);
    schedule();
  }
  function input(phase, id, x, y) {
    const p = position(x, y);
    if (phase === "down") {
      const ok = begin(id, p);
      if (ok) {
        schedule();
      } else if (!c.owners.has("attack")) {
        clearAttackTimer();
      }
      return ok;
    }
    if (!c.active.has(id) && !touches.has(id)) {
      return false;
    }
    if (editing && phase !== "move") {
      finishEdit(id, p, phase === "cancel");
      return true;
    }
    if (editing) {
      return true;
    }
    if (phase === "move") {
      c.move(id, p);
    } else {
      c.end(id, p, now(), phase === "cancel");
      if (!c.owners.has("attack")) {
        clearAttackTimer();
      }
    }
    schedule();
    return true;
  }
  function bindInput() {
    if (window.PointerEvent) {
      bindPointer();
      return;
    }
    const events = { touchstart: "down", touchmove: "move", touchend: "up", touchcancel: "cancel" };
    Object.keys(events).forEach(name => svg.addEventListener(name, e => {
      let owned = false;
      for (let i = 0; i < e.changedTouches.length; i++) {
        const t = e.changedTouches[i];
        if (input(events[name], t.identifier, t.clientX, t.clientY)) {
          owned = true;
        }
      }
      if (owned && e.cancelable) {
        e.preventDefault();
      }
    }, { passive: false }));
  }
  function handlePointer(phase, e) {
    if (phase === "down" && e.button !== 0) {
      return;
    }
    if (!input(phase, e.pointerId, e.clientX, e.clientY) || phase !== "down") {
      return;
    }
    try {
      svg.setPointerCapture(e.pointerId);
    } catch (error) {
      if (!hasCapture(e.pointerId)) {
        input("cancel", e.pointerId, e.clientX, e.clientY);
      }
    }
  }
  function bindPointer() {
    const phases = {
      pointerdown: "down", pointermove: "move", pointerup: "up",
      pointercancel: "cancel", lostpointercapture: "cancel"
    };
    Object.keys(phases).forEach(name => svg.addEventListener(name, e => handlePointer(phases[name], e)));
    window.addEventListener("pointerup", e => handlePointer("up", e));
    window.addEventListener("pointercancel", e => handlePointer("cancel", e));
  }
  function motion(e) {
    if (!gyro || document.hidden || !e.rotationRate) {
      return;
    }
    const t = now(), dt = Math.min(50, t - gyroAt) / 1000;
    gyroAt = t;
    const x = e.rotationRate.alpha, y = e.rotationRate.beta;
    if (!Number.isFinite(x) || !Number.isFinite(y)) {
      return;
    }
    updateLook(x * dt, y * dt);
  }
  async function toggleGyro() {
    if (gyro || gyroPending) {
      stopGyro();
      return;
    }
    const sensor = window.DeviceMotionEvent;
    if (!sensor) {
      $("feed").textContent = "无体感接口，可滑动视角";
      return;
    }
    const request = ++gyroRequest;
    gyroPending = true;
    try {
      const allowed = !sensor.requestPermission || (await sensor.requestPermission()) === "granted";
      if (request !== gyroRequest || document.hidden) {
        return;
      }
      if (!allowed) {
        $("feed").textContent = "未启用传感器，可滑动视角";
        return;
      }
      gyro = true;
      gyroAt = now();
      window.addEventListener("devicemotion", motion);
      $("gyro").setAttribute("aria-pressed", "true");
      $("gyro").textContent = "关闭体感视角";
      $("feed").textContent = "等待体感数据；仍可滑动视角";
    } catch (error) {
      if (request === gyroRequest) {
        $("feed").textContent = "体感不可用，可滑动视角";
      }
    } finally {
      if (request === gyroRequest) {
        gyroPending = false;
      }
    }
  }
  function stopGyro() {
    gyroRequest++;
    gyroPending = false;
    gyro = false;
    window.removeEventListener("devicemotion", motion);
    $("gyro").setAttribute("aria-pressed", "false");
    $("gyro").textContent = "开启体感视角";
  }
  function background() {
    reset();
    stopGyro();
  }
  function setup() {
    restoreStorage();
    rebuild();
    bindInput();
    window.addEventListener("p18-frame-cap", setFrameCap);
    $("left").onchange = rebuild;
    $("fingers").onchange = rebuild;
    $("gyro").onclick = toggleGyro;
    $("edit").onclick = () => {
      reset();
      editing = !editing;
      $("edit").setAttribute("aria-pressed", String(editing));
      $("feed").textContent = editing ? "拖动一个按键，松手保存位置" : "键位已锁定";
    };
    $("defaults").onclick = () => {
      delete custom[templateKey()];
      saveStorage();
      rebuild();
    };
    window.addEventListener("resize", resizePad);
    window.addEventListener("blur", background);
    window.addEventListener("pagehide", background);
    svg.addEventListener("contextmenu", e => e.preventDefault());
    document.addEventListener("visibilitychange", () => {
      if (document.hidden) {
        background();
      }
    });
    if (window.ResizeObserver) {
      new ResizeObserver(resizePad).observe(svg);
    }
    window.addEventListener("message", e => {
      if (location.origin !== "https://p18.invalid" || window.parent !== window || window.opener) {
        return;
      }
      if (e.origin && e.origin !== "null" && e.origin !== location.origin) {
        return;
      }
      if (e.source && e.source !== window) {
        return;
      }
      if (e.data !== "p18-haptics" || e.ports.length !== 1) {
        return;
      }
      if (port) {
        port.close();
      }
      port = e.ports[0];
    });
  }
  setup();
}
