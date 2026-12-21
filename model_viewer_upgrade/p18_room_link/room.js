"use strict";
const code = document.getElementById("code"),
  state = document.getElementById("state"),
  copy = document.getElementById("copy");
const allowed = /^[23456789ABCDEFGHJKMNPQRSTUVWXYZ]{6}$/;
function sync() {
  const text = code.value.trim().toUpperCase();
  const ok = allowed.test(text);
  copy.disabled = !ok;
  state.textContent = ok
    ? "/room join " + text
    : "6 位字母数字；不使用 0、O、1、I、L。";
  return ok ? "/room join " + text : "";
}
function fromFragment() {
  const incoming = location.hash.slice(1).toUpperCase();
  code.value = allowed.test(incoming) ? incoming : "";
  sync();
}
window.addEventListener("hashchange", fromFragment);
fromFragment();
code.addEventListener("input", sync);
copy.addEventListener("click", async () => {
  const cmd = sync();
  if (!cmd) {
    return;
  }
  try {
    await navigator.clipboard.writeText(cmd);
    state.textContent = "已复制：" + cmd;
  } catch {
    state.textContent = "可手动复制：" + cmd;
  }
});
sync();
