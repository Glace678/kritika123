/* 【职责】在自有道场对触控按钮绑定真实指针和键盘所有者。
 * 【上下游】传入当前课程可交互状态、共享按住集合及按下/松开回调。
 * 【不变量】同一来源只按下/释放一次；取消、失焦或丢捕获保持原松开行为。
 * 【复核】已有真实浏览器键盘、组合按键和指针输入回归。 */
function buttonKeys(node, ready, start, finish) {
  const activation = ["Space", "Enter"];
  node.addEventListener("keydown", (e) => {
    if (!ready() || e.altKey || e.ctrlKey || e.metaKey || !activation.includes(e.code)) {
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
export function tapButton(node, owners, ready, down, up) {
  const prefix = "button:" + (node.id || node.dataset.walk) + ":";
  function start(source) {
    const owner = prefix + source;
    if (!owners.has(owner)) {
      owners.add(owner);
      down(owner);
    }
  }
  function finish(source) {
    const owner = prefix + source;
    if (!owners.delete(owner)) {
      return false;
    }
    up(owner);
    return true;
  }
  node.addEventListener("pointerdown", (e) => {
    if (ready()) {
      e.preventDefault();
      node.setPointerCapture(e.pointerId);
      start(e.pointerId);
    }
  });
  for (const event of ["pointerup", "pointercancel", "lostpointercapture"]) {
    node.addEventListener(event, (e) => finish(e.pointerId));
  }
  buttonKeys(node, ready, start, finish);
}
