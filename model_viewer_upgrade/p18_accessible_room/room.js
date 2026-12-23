import { readPrefs, writePrefs } from "./prefs.js";
const el = (id) => document.getElementById(id),
  p = readPrefs();
let serial = 0;
el("mode").value = p.mode;
el("strength").value = p.strength;
el("reduce").checked = p.reduce;
function label() {
  el("percent").textContent = el("strength").value + "%";
}
function preview(save) {
  label();
  const value = {
    mode: el("mode").value,
    strength: Number(el("strength").value),
    reduce: el("reduce").checked,
  };
  const persisted = save && writePrefs(value),
    seq = ++serial,
    img = el("frame");
  let savedMessage = "";
  if (save) {
    savedMessage = persisted ? "已保存本机显示偏好；" : "本机存储不可用，仅本次预览；";
  }
  img.onload = () => {
    if (seq === serial) {
      el("state").textContent =
        savedMessage +
        "静态预览：" +
        value.mode +
        " " +
        value.strength +
        "%。";
    }
  };
  img.onerror = () => {
    if (seq === serial) {
      el("state").textContent =
        savedMessage +
        "未绑定可信本机着色器，未声称产生渲染。";
    }
  };
  img.src =
    "sample/" +
    value.mode +
    "/" +
    value.strength +
    "/" +
    (value.reduce ? "soft" : "ordinary") +
    ".png";
  if (save) {
    el("apply").disabled = true;
    setTimeout(() => {
      el("apply").disabled = false;
    }, 700);
  }
}
el("apply").addEventListener("click", () => preview(true));
el("strength").addEventListener("input", label);
preview(false);
