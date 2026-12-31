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
    const stickRadius = Math.min(h - 2 * edge, (w - 2 * edge) * 0.90) * 0.115;
    return {
      w,
      h,
      left,
      fingers,
      buttons,
      cancel,
      stickRadius,
      home: p(Math.min(w * 0.22, 106), yBottom - 25),
      positive: left ? -1 : 1,
      playable: w >= 304 && h >= 216
    };
  }
  function buttonFits(layout, point) {
    return point.x >= edge + radius && point.x <= layout.w - edge - radius &&
      point.y >= edge + radius && point.y <= layout.h - edge - radius &&
      distance(point, layout.cancel) >= 51 && distance(point, layout.home) >= 63;
  }
  function relocate(layout, key, point) {
    if (!Object.prototype.hasOwnProperty.call(layout.buttons, key) || !buttonFits(layout, point)) {
      return false;
    }
    for (const [other, position] of Object.entries(layout.buttons)) {
      if (other !== key && distance(point, position) < 51) {
        return false;
      }
    }
    layout.buttons[key] = { x: point.x, y: point.y };
    return true;
  }
  function savedPoint(layout, value) {
    if (!Array.isArray(value) || value.length !== 2 || !value.every(Number.isFinite)) {
      return null;
    }
    const point = { x: layout.w * (layout.left ? 1 - value[0] : value[0]), y: layout.h * value[1] };
    return buttonFits(layout, point) ? point : null;
  }
  function touchingButtons(buttons) {
    const names = Object.keys(buttons), conflicts = new Set();
    for (let i = 0; i < names.length; i++) {
      for (let j = 0; j < i; j++) {
        const first = names[i], second = names[j];
        if (distance(buttons[first], buttons[second]) < 51) {
          conflicts.add(first);
          conflicts.add(second);
        }
      }
    }
    return conflicts;
  }
  function restoreButtons(layout, saved) {
    // Evaluate the final arrangement, not the order properties happened to be written to storage.
    const positions = { ...layout.buttons }, changed = new Set();
    for (const key of Object.keys(positions)) {
      const point = savedPoint(layout, saved[key]);
      if (point && distance(point, positions[key]) > 0) {
        changed.add(key);
        positions[key] = point;
      }
    }
    while (changed.size) {
      const rejected = [...touchingButtons(positions)].filter(key => changed.has(key));
      if (!rejected.length) {
        break;
      }
      for (const key of rejected) {
        positions[key] = layout.buttons[key];
        changed.delete(key);
      }
    }
    Object.assign(layout.buttons, positions);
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
    if (rightX < layout.w * 0.5) {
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
  function axis(origin, point, layout) {
    const r = layout && Number.isFinite(layout.stickRadius) && layout.stickRadius > 0
      ? layout.stickRadius
      : 45;
    const dx = (point.x - origin.x) / r,
      dz = (origin.y - point.y) / r,
      rawMagnitude = Math.hypot(dx, dz);
    if (rawMagnitude <= 0.10) {
      return { x: 0, y: 0, z: 0, rawMagnitude };
    }
    const scale = Math.min(1, (rawMagnitude - 0.10) / 0.90) / rawMagnitude;
    const mx = dx * scale,
      mz = dz * scale;
    return { x: mx, y: mz, z: mz, rawMagnitude };
  }
  window.P18Layout = { make, pick, aim, axis, relocate, restoreButtons, heading, names, radius, cap, insideSafe };
}
