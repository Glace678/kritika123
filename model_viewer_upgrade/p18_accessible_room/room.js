import { readPrefs, writePrefs } from "./prefs.js";
const el = (id) => document.getElementById(id),
  COOLDOWN_MS = 700,
  p = readPrefs();
let serial = 0;
let cooling = false;
let cooldownTimer = 0;
el("mode").value = p.mode;
el("strength").value = p.strength;
el("reduce").checked = p.reduce;
function label() {
  const text = el("strength").value + "%";
  el("percent").textContent = text;
  el("strength").setAttribute("aria-valuetext", text);
}
function startCooldown() {
  const applyBtn = el("apply");
  cooling = true;
  applyBtn.setAttribute("aria-disabled", "true");
  if (cooldownTimer) {
    clearTimeout(cooldownTimer);
  }
  cooldownTimer = setTimeout(() => {
    cooldownTimer = 0;
    cooling = false;
    applyBtn.removeAttribute("aria-disabled");
  }, COOLDOWN_MS);
}
function preview(save) {
  if (save && cooling) {
    return;
  }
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
    startCooldown();
  }
}
el("apply").addEventListener("click", () => preview(true));
el("strength").addEventListener("input", label);
preview(false);
