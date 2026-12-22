/* 【模块职责】安全边缘、分指模板、镜像布局和五向扇选。
 * 【上下游】传练习区 CSS 像素；输出圆形热区、局部坐标和方向。
 * 【不变量】手掌侧坐标只镜像一次，功能键至少 48px，系统边缘不拿指针。
 * 【修改指南】修改控制位置时同步检查左右手、窄屏与三/四指上排。 */
"use strict";
{
  const edge = 12;
  const radius = 24;
  const heading = [0, 1, 2, 3, 4].map(i => ((-164 + i * 22) * Math.PI) / 180);
  const names = {
    attack: "普攻",
    dodge: "闪避",
    guard: "格挡",
    wheel: "技能",
    ex: "觉醒",
    lock: "锁敌"
  };
  function cap(v, lo, hi) {
    return Math.min(hi, Math.max(lo, v));
  }
  function distance(a, b) {
    return Math.hypot(a.x - b.x, a.y - b.y);
  }
  function make(w, h, fingers, left) {
    const xRight = w - edge - radius,
      yBottom = h - edge - radius;
    const p = (x, y) => ({ x: left ? w - x : x, y: y });
    const buttons = {
      attack: p(xRight - 54, yBottom),
      dodge: p(xRight, yBottom),
      guard: p(xRight, yBottom - 56),
      wheel: p(xRight - 60, yBottom - 63),
      ex: p(xRight - 115, yBottom - 110),
      lock: p(xRight - 61, edge + radius)
    };
    if (fingers >= 3) {
      buttons.guard = p(xRight, edge + radius);
    }
    if (fingers === 4) {
      buttons.ex = p(edge + radius, edge + radius);
    }
    const cancel = p(xRight, edge + radius + (fingers >= 3 ? 56 : 0));
    return {
      w,
      h,
      left,
      fingers,
      buttons,
      cancel,
      home: p(Math.min(w * 0.22, 106), yBottom - 25),
      positive: left ? -1 : 1,
      playable: w >= 304 && h >= 216
    };
  }
  function relocate(l, key, point) {
    if (!Object.prototype.hasOwnProperty.call(l.buttons, key)) {
      return false;
    }
    if (point.x < edge + radius || point.x > l.w - edge - radius) {
      return false;
    }
    if (point.y < edge + radius || point.y > l.h - edge - radius) {
      return false;
    }
    if (distance(point, l.cancel) < 51 || distance(point, l.home) < 63) {
      return false;
    }
    for (const other of Object.keys(l.buttons)) {
      if (other !== key && distance(point, l.buttons[other]) < 51) {
        return false;
      }
    }
    l.buttons[key] = { x: point.x, y: point.y };
    return true;
  }
  function insideSafe(layout, point) {
    return layout.playable && point.x >= edge && point.y >= edge &&
      point.x <= layout.w - edge && point.y <= layout.h - edge;
  }
  function pick(layout, point) {
    if (!insideSafe(layout, point)) {
      return "edge";
    }
    for (const key of Object.keys(layout.buttons)) {
      if (distance(point, layout.buttons[key]) <= radius) {
        return key;
      }
    }
    const rightX = layout.left ? layout.w - point.x : point.x;
    if (rightX < layout.w * 0.4 && point.y > layout.h * 0.44) {
      return "stick";
    }
    return "camera";
  }
  function aim(layout, origin, point) {
    const dx = point.x - origin.x,
      dy = point.y - origin.y;
    const len = Math.hypot(dx, dy);
    if (distance(point, layout.cancel) <= 28) {
      return { cancel: true, slot: 0, x: 0, y: 0 };
    }
    if (len < 17) {
      return { cancel: false, slot: 0, x: 0, y: 0 };
    }
    const dots = heading.map(a => layout.positive * dx * Math.cos(a) + dy * Math.sin(a));
    const best = Math.max.apply(null, dots);
    const slot = best / len < 0.42 ? 0 : dots.indexOf(best) + 1;
    return { cancel: false, slot, x: dx / len, y: dy / len };
  }
  function axis(origin, point) {
    const dx = point.x - origin.x,
      dy = point.y - origin.y,
      length = Math.hypot(dx, dy);
    const mag = cap((length - 5.4) / 39.6, 0, 1);
    if (!mag) {
      return { x: 0, y: 0 };
    }
    return { x: (dx / length) * mag, y: (dy / length) * mag };
  }
  window.P18Layout = { make, pick, aim, axis, relocate, heading, names, radius, cap, insideSafe };
}
