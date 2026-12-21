// 【模块职责】允许玩家移动光源，实时重新组合真实烘焙的六向烟雾光图。
// 【上下游】只从工坊同源读取固定二进制图集；Canvas 以线性散射和软深度合成。
// 【不变量】本页所有输入只改视觉；预览为量化数据，不伪称每转一次光就重新解流体。
// 【修改指南】输入范围由可操作的 HTML 控件定义；无外部地址、无任意命令。
const $ = (key) => document.getElementById(key);
const canvas = $("frame"),
  ctx = canvas.getContext("2d");
let field = null;
function cover(x, y) {
  if (x > 0.63 + 0.06 * y && y > 0.18 && y < 0.79) {
    return 0.11;
  }
  if (y > 0.72 && y < 0.9 && x < 0.58) {
    return 0.64 - (0.54 * (y - 0.72)) / 0.18;
  }
  return 1;
}
function pixel(i, x, y, light, wall) {
  const a = field[i + 6] / 255,
    depth = field[i + 7] / 255,
    heat = field[i + 8] / 255;
  const z = wall ? cover(x, y) : 1;
  const t = Math.max(0, Math.min(1, (z - depth) / 0.2)),
    fade = t * t * (3 - 2 * t);
  let energy = 0;
  for (let k = 0; k < 3; k++) {
    const side = light[k] >= 0 ? k : 3 + k;
    energy += (light[k] * light[k] * field[i + side]) / 255;
  }
  const smoke = [0.68, 0.78, 0.92],
    fire = [0.3, 0.075, 0.018],
    bg = [0.025, 0.032, 0.048];
  return smoke.map((v, k) =>
    Math.round(
      255 *
        Math.min(
          1,
          Math.max(0, (v * energy + fire[k] * heat * a + 0.045 * a) * fade + (1 - a * fade) * bg[k])
        ) **
          (1 / 2.2)
    )
  );
}
function paint() {
  if (!field) {
    return;
  }
  const yaw = Number($("yaw").value),
    h = Number($("pitch").value);
  $("degrees").textContent = yaw + "°";
  $("elevation").textContent = h + "°";
  const t = (yaw * Math.PI) / 180,
    e = (h * Math.PI) / 180;
  const light = [Math.sin(t) * Math.cos(e), Math.sin(e), Math.cos(t) * Math.cos(e)];
  const w = canvas.width,
    height = canvas.height,
    img = ctx.createImageData(w, height);
  const wall = $("wall").checked;
  for (let j = 0; j < w * height; j++) {
    const rgb = pixel(j * 9, ((j % w) + 0.5) / w, (Math.floor(j / w) + 0.5) / height, light, wall);
    img.data.set([...rgb, 255], 4 * j);
  }
  ctx.putImageData(img, 0, 0);
  canvas.dataset.mode = yaw + ":" + h + ":" + Number($("wall").checked);
}
async function init() {
  const response = await fetch("atlas");
  if (!response.ok) {
    throw new Error("未载入已核实的图集；请先用 render-sixway 生成并用其 SHA-256 加载。");
  }
  const bytes = await response.arrayBuffer(),
    view = new DataView(bytes);
  canvas.width = view.getUint16(8, true);
  canvas.height = view.getUint16(10, true);
  field = new Uint8Array(bytes, 12);
  $("controls").disabled = false;
  paint();
  $("status").textContent = "已就绪：" + canvas.width + "×" + canvas.height + "，六向重照。";
}
["yaw", "pitch", "wall"].forEach((k) => $(k).addEventListener("input", paint));
$("front").addEventListener("click", () => {
  $("yaw").value = 0;
  $("pitch").value = 0;
  paint();
});
$("back").addEventListener("click", () => {
  $("yaw").value = 180;
  $("pitch").value = 0;
  paint();
});
init().catch((error) => {
  $("status").textContent = error.message;
});
