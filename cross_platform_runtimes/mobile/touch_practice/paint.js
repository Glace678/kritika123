/* 【模块职责】在静止时零重绘的低复杂度 SVG 练习视图。
 * 【上下游】布局和练习室状态进来；输出持有指针、选招与移动的可见反馈。
 * 【不变量】背景与 48px 热区只在布局变化时建，更新不触及原生窗口和游戏。
 * 【修改指南】不要依赖 coalesced events、WebGL、常驻动画循环或图片下载。 */
"use strict";
{
  const L = window.P18Layout,
    ns = "http://www.w3.org/2000/svg";
  function node(parent, tag, attrs, body) {
    const e = document.createElementNS(ns, tag);
    for (const k of Object.keys(attrs)) {
      e.setAttribute(k, String(attrs[k]));
    }
    if (body) {
      e.textContent = body;
    }
    parent.appendChild(e);
    return e;
  }
  function dot(p, pos, r, fill, stroke, more) {
    return node(p, "circle", Object.assign({ cx: pos.x, cy: pos.y, r, fill, stroke }, more));
  }
  function label(p, pos, text, extra) {
    return node(p, "text", Object.assign({ x: pos.x, y: pos.y }, extra), text);
  }
  function clear(e) {
    while (e.firstChild) {
      e.removeChild(e.firstChild);
    }
  }
  function drawLayout(svg, l) {
    const base = svg.querySelector("#base"),
      targets = svg.querySelector("#targets");
    clear(base);
    clear(targets);
    svg.setAttribute("viewBox", "0 0 " + l.w + " " + l.h);
    if (!l.playable) {
      label(base, { x: l.w / 2, y: l.h / 2 }, "练习区太小，请旋转或放大");
      return;
    }
    node(base, "path", {
      d: "M 0 " + l.h * 0.6 + " Q " + l.w * 0.5 + " " + l.h * 0.35 + " " + l.w + " " + l.h * 0.6,
      fill: "none",
      stroke: "#244251"
    });
    dot(base, l.home, 44, "#142f3b", "#3f6671");
    label(base, l.home, "移动");
    for (const k of Object.keys(l.buttons)) {
      dot(targets, l.buttons[k], L.radius, "#1c394a", "#7dabb2", { "data-key": k });
      label(targets, l.buttons[k], L.names[k]);
    }
    dot(base, l.cancel, 23, "#312f39", "#b28d8d", { "data-key": "cancel" });
    label(base, l.cancel, "取消", { class: "fine" });
  }
  function wheel(p, l, e) {
    for (let i = 0; i < L.heading.length; i++) {
      const a = L.heading[i],
        pos = { x: e.start.x + l.positive * 66 * Math.cos(a), y: e.start.y + 66 * Math.sin(a) };
      const chosen = e.aim && !e.aim.cancel && e.aim.slot === i + 1;
      dot(p, pos, 11, chosen ? "#21856b" : "#1c3540", "#87b5ac");
      label(p, pos, String(i + 1), { class: "fine" });
    }
    if (e.aim && e.aim.cancel) {
      dot(p, l.cancel, 26, "none", "#ffd59a");
    }
  }
  function drawState(svg, controller, model) {
    const p = svg.querySelector("#cursor"),
      l = controller.layout;
    clear(p);
    if (!l.playable) {
      return;
    }
    const center = {
      x: l.w * 0.5 + model.pos.x * l.w * 0.1,
      y: l.h * 0.43 + model.pos.y * l.h * 0.15
    };
    dot(p, center, 8, controller.locked ? "#ffd59a" : "#79d8bf", "#f3fffb", {
      "data-actor": "practice"
    });
    const tip = {
      x: center.x + 22 * Math.cos(model.yaw),
      y: center.y + 22 * Math.sin(model.yaw) + model.pitch * 5
    };
    node(p, "line", {
      x1: center.x,
      y1: center.y,
      x2: tip.x,
      y2: tip.y,
      stroke: "#f4dd9d",
      "stroke-width": 3
    });
    const stick = controller.current("stick");
    if (stick) {
      const a = L.axis(stick.start, stick.last);
      dot(p, stick.start, 44, "none", "#86c0b6");
      dot(
        p,
        { x: stick.start.x + a.x * 30, y: stick.start.y + a.y * 30 },
        13,
        "#88ddbf",
        "#b7ffea"
      );
    }
    for (const key of ["guard", "attack", "dodge", "ex"]) {
      if (controller.owners.has(key)) {
        dot(p, l.buttons[key], 25, "none", "#ffd59a");
      }
    }
    const w = controller.current("wheel");
    if (w) {
      wheel(p, l, w);
    }
  }
  window.P18Paint = { drawLayout, drawState };
}
