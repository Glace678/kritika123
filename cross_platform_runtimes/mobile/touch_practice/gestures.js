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
      this.pendingIssuedAt = -1;
      this.repeatAt = Infinity;
      this.locked = false;
      this.lastTime = -1;
      this.outerAt = -1;
      this.sprint = false;
    }
    advanceClock(time) {
      if (!Number.isFinite(time) || time < 0 || time < this.lastTime) {
        this.reset();
        return false;
      }
      this.lastTime = time;
      return true;
    }
    stopMovement() {
      this.outerAt = -1;
      this.sprint = false;
      this.intent("move", { x: 0, y: 0, z: 0, sprint: false });
    }
    sprinting(now) {
      const t = now === undefined ? this.lastTime : now;
      return this.sprint || (this.outerAt >= 0 && Number.isFinite(t) && t >= this.outerAt && t - this.outerAt >= 250);
    }
    intent(kind, data) {
      const event = Object.assign({ kind, serial: ++this.next }, data);
      this.emit(event);
      return event.serial;
    }
    attack(time) {
      this.pending = this.next + 1;
      this.pendingIssuedAt = time;
      this.repeatAt = Infinity;
      this.intent("attack", {});
    }
    accept(serial, notBefore, now) {
      if (!this.owners.has("attack") || serial <= 0 || serial !== this.pending) {
        return false;
      }
      if (!Number.isFinite(notBefore) || notBefore < 0 || this.repeatAt !== Infinity) {
        return false;
      }
      if (this.pendingIssuedAt < 0 || notBefore < this.pendingIssuedAt) {
        return false;
      }
      if (now !== undefined) {
        if (!Number.isFinite(now) || now < 0 || now < this.pendingIssuedAt) {
          return false;
        }
        if (now - this.pendingIssuedAt > 500) {
          this.pending = 0;
          this.pendingIssuedAt = -1;
          this.repeatAt = Infinity;
          return false;
        }
      } else if (this.lastTime >= 0 && this.lastTime - this.pendingIssuedAt > 500) {
        this.pending = 0;
        this.pendingIssuedAt = -1;
        this.repeatAt = Infinity;
        return false;
      }
      if (notBefore - this.pendingIssuedAt > 500) {
        this.pending = 0;
        this.pendingIssuedAt = -1;
        this.repeatAt = Infinity;
        return false;
      }
      this.repeatAt = notBefore;
      return true;
    }
    tick(time) {
      if (!this.advanceClock(time)) {
        return false;
      }
      if (!this.owners.has("attack") || this.pending === 0) {
        return false;
      }
      if (this.pendingIssuedAt >= 0 && time - this.pendingIssuedAt > 500) {
        this.pending = 0;
        this.pendingIssuedAt = -1;
        this.repeatAt = Infinity;
        return false;
      }
      if (time < this.repeatAt) {
        return false;
      }
      this.attack(time);
      return true;
    }
    begin(id, point, time) {
      if (!this.advanceClock(time)) {
        return false;
      }
      const key = L.pick(this.layout, point);
      if (key === "edge" || this.active.has(id) || this.owners.has(key)) {
        return false;
      }
      const entry = { key, start: point, last: point, time, aim: null };
      this.active.set(id, entry);
      this.owners.set(key, id);
      if (key === "attack") {
        this.attack(time);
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
        this.stopMovement();
      }
      return true;
    }
    move(id, point, time) {
      const t = time === undefined ? this.lastTime : time;
      if (time !== undefined || this.lastTime >= 0) {
        if (!this.advanceClock(t)) {
          return false;
        }
      }
      const e = this.active.get(id);
      if (!e) {
        return false;
      }
      if (e.key === "stick") {
        const a = L.axis(e.start, point, this.layout);
        if (a.rawMagnitude <= 0.10) {
          this.stopMovement();
        } else {
          if (a.rawMagnitude > 1.25) {
            if (this.outerAt < 0) {
              this.outerAt = t;
            }
            this.sprint = this.sprint || (t - this.outerAt >= 250);
          } else {
            this.sprint = (this.sprint || (this.outerAt >= 0 && t - this.outerAt >= 250)) && a.rawMagnitude >= 0.80;
            this.outerAt = -1;
          }
          this.intent("move", { x: a.x, y: a.y, z: a.z, sprint: this.sprint });
        }
      }
      if (e.key === "camera") {
        this.intent("look", { x: point.x - e.last.x, y: point.y - e.last.y });
      }
      if (e.key === "wheel") {
        e.aim = L.aim(this.layout, e.start, point);
      }
      e.last = point;
      return true;
    }
    finishPointer(id, point, time, cancelled) {
      const e = this.active.get(id);
      if (!e) {
        return false;
      }
      this.active.delete(id);
      this.owners.delete(e.key);
      if (e.key === "attack") {
        this.pending = 0;
        this.pendingIssuedAt = -1;
        this.repeatAt = Infinity;
      }
      if (e.key === "stick") {
        this.stopMovement();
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
      return true;
    }
    end(id, point, time, cancelled) {
      if (!this.advanceClock(time)) {
        return false;
      }
      return this.finishPointer(id, point, time, cancelled);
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
      const entries = [...this.active.entries()];
      for (const [id, entry] of entries) {
        this.finishPointer(id, entry.last, time, true);
      }
      this.pending = 0;
      this.pendingIssuedAt = -1;
      this.repeatAt = Infinity;
      this.outerAt = -1;
      this.sprint = false;
      this.lastTime = -1;
    }
    current(key) {
      return this.active.get(this.owners.get(key));
    }
  }
  window.P18Gestures = Gestures;
}
