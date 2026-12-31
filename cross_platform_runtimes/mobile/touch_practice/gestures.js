/* 【模块职责】将本面板的指针变成移动轴、视角与离散“意图”，不解析游戏协议。
 * 【上下游】宿主给单调时间；只有宿主确认某一精确意图编号，长按才能请求下一次。
 * 【不变量】每个功能同刻只归一指；取消/失焦不会出招、续发、误认旧回执。
 * 【修改指南】实际职业判定永远由宿主决定；不要把练习室回执延时当成原版帧窗。 */
"use strict";
{
  const L = window.P18Layout;
  class Gestures {
    constructor(layout, emit) {
      this.layout = layout;
      this.emit = emit;
      this.active = new Map();
      this.owners = new Map();
      this.next = 0;
      this.pending = 0;
      this.repeatAt = Infinity;
      this.locked = false;
    }
    intent(kind, data) {
      const event = Object.assign({ kind, serial: ++this.next }, data);
      this.emit(event);
      return event.serial;
    }
    attack() {
      this.pending = this.next + 1;
      this.repeatAt = Infinity;
      this.intent("attack", {});
    }
    accept(serial, notBefore) {
      if (!this.owners.has("attack") || serial !== this.pending) {
        return false;
      }
      if (!Number.isFinite(notBefore) || this.repeatAt !== Infinity) {
        return false;
      }
      this.repeatAt = notBefore;
      return true;
    }
    tick(time) {
      if (time < this.repeatAt || !this.owners.has("attack")) {
        return;
      }
      this.attack();
    }
    reclaimOwner(key, time) {
      const ownerId = this.owners.get(key);
      if (ownerId === undefined) {
        return false;
      }
      const entry = this.active.get(ownerId);
      if (!entry) {
        this.owners.delete(key);
        return true;
      }
      this.end(ownerId, entry.last, time, true);
      return true;
    }
    begin(id, point, time) {
      if (this.active.has(id)) {
        const old = this.active.get(id);
        this.end(id, old.last, time, true);
      }
      const key = L.pick(this.layout, point);
      if (key === "edge" || this.owners.has(key)) {
        return false;
      }
      const entry = { key, start: point, last: point, time, aim: null };
      this.active.set(id, entry);
      this.owners.set(key, id);
      if (key === "attack") {
        this.attack();
      }
      if (key === "guard") {
        this.intent("guard-on", {});
      }
      if (key === "dodge") {
        this.intent("dodge", {});
      }
      if (key === "lock") {
        this.locked = !this.locked;
        this.intent("lock", { enabled: this.locked });
      }
      if (key === "stick") {
        this.intent("move", { x: 0, y: 0 });
      }
      return true;
    }
    move(id, point) {
      const e = this.active.get(id);
      if (!e) {
        return;
      }
      if (e.key === "stick") {
        this.intent("move", L.axis(e.start, point));
      }
      if (e.key === "camera") {
        this.intent("look", { x: point.x - e.last.x, y: point.y - e.last.y });
      }
      if (e.key === "wheel") {
        e.aim = L.aim(this.layout, e.start, point);
      }
      e.last = point;
    }
    end(id, point, time, cancelled) {
      const e = this.active.get(id);
      if (!e) {
        return;
      }
      this.active.delete(id);
      this.owners.delete(e.key);
      if (e.key === "attack") {
        this.pending = 0;
        this.repeatAt = Infinity;
      }
      if (e.key === "stick") {
        this.intent("move", { x: 0, y: 0 });
      }
      if (e.key === "guard") {
        this.intent("guard-off", {});
      }
      if (e.key === "wheel" && !cancelled) {
        this.releaseWheel(e, point);
      }
      if (e.key === "ex" && !cancelled) {
        this.releaseEX(e, point, time);
      }
    }
    releaseWheel(e, point) {
      const aim = L.aim(this.layout, e.start, point);
      if (!L.insideSafe(this.layout, point) || aim.cancel || !aim.slot) {
        this.intent("skill-cancel", {});
        return;
      }
      this.intent("skill", { slot: aim.slot, x: aim.x, y: aim.y });
    }
    releaseEX(e, point, time) {
      const side = Math.sign(e.start.x - this.layout.w * .5) || this.layout.positive;
      const inward = (e.start.x - point.x) * side;
      if (L.insideSafe(this.layout, point) && time - e.time >= 260 && inward >= 32) {
        this.intent("ex", {});
      }
    }
    reset(time) {
      for (const pair of this.active) {
        this.end(pair[0], pair[1].last, time, true);
      }
      this.pending = 0;
      this.repeatAt = Infinity;
    }
    current(key) {
      return this.active.get(this.owners.get(key));
    }
  }
  window.P18Gestures = Gestures;
}
