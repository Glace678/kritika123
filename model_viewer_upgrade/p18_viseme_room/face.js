// 【模块职责】绘制工程自有的十二槽嘴形示意，不利用或声称使用原游戏骨骼。
// 【上下游】两个口型编号与过渡比例进入；在 Canvas 上输出唇、齿与舌的教学示意。
// 【不变量】没有按声音伪造角色表情标签，也不把低置信辅音显示为人工精确对齐。
// 【修改指南】每行依次是半宽、开口、露齿、露舌，新增角色绑定必须获得对应形态资料。
export const VISEME_SHAPES = Object.freeze([
  "REST",
  "MBP",
  "FV",
  "TH",
  "TDN",
  "SZ",
  "SHCH",
  "A",
  "E",
  "I",
  "O",
  "U"
]);
const VISEME_INDEX_BY_NAME = new Map(
  VISEME_SHAPES.map((name, index) => [name, index])
);
export function resolveVisemeIndex(value) {
  if (typeof value === "number") {
    if (Number.isSafeInteger(value) && value >= 0 && value < VISEME_SHAPES.length) {
      return value === 0 ? 0 : value;
    }
    return 0;
  }
  if (typeof value === "string") {
    const index = VISEME_INDEX_BY_NAME.get(value.trim().toUpperCase());
    return index === undefined ? 0 : index;
  }
  return 0;
}
export function clampUnitWeight(value) {
  if (typeof value !== "number" || !Number.isFinite(value) || value <= 0) {
    return 0;
  }
  if (value >= 1) {
    return 1;
  }
  return value;
}
const poses = [
  [48, 2, 0, 0],
  [50, 1, 0, 0],
  [53, 7, 0.85, 0],
  [45, 13, 0.42, 0.8],
  [43, 16, 0.3, 0.64],
  [54, 8, 0.74, 0.12],
  [39, 11, 0.62, 0.05],
  [52, 37, 0.14, 0.42],
  [57, 20, 0.38, 0.21],
  [66, 10, 0.53, 0.1],
  [35, 31, 0.08, 0.18],
  [23, 23, 0, 0.08]
];
function ellipse(ctx, x, y, w, h, color) {
  if (w < 0 || h < 0) {
    return;
  }
  ctx.fillStyle = color;
  ctx.beginPath();
  ctx.ellipse(x, y, w, h, 0, 0, Math.PI * 2);
  ctx.fill();
}
export function draw(canvas, a, b, t) {
  if (!canvas || typeof canvas.getContext !== "function") {
    return;
  }
  const ctx = canvas.getContext("2d");
  if (!ctx) {
    return;
  }
  const from = poses[resolveVisemeIndex(a)];
  const to = poses[resolveVisemeIndex(b)];
  const weight = clampUnitWeight(t);
  const v = from.map((p, k) => p + (to[k] - p) * weight);
  ctx.fillStyle = "#263141";
  ctx.fillRect(0, 0, 520, 268);
  ellipse(ctx, 260, 114, 111, 111, "#d4a68f");
  ellipse(ctx, 219, 91, 14, 4, "#473d49");
  ellipse(ctx, 301, 91, 14, 4, "#473d49");
  const [w, h, teeth, tongue] = v;
  ellipse(ctx, 260, 157, w + 4, h + 4, "#995f6b");
  ellipse(ctx, 260, 157, w, Math.max(h, 1), "#492f45");
  if (teeth > 0.05 && h > 4) {
    ellipse(ctx, 260, 155 - h * 0.42, w * 0.83, Math.max(1, h * teeth * 0.35), "#f3e5cf");
  }
  if (tongue > 0.05 && h > 5) {
    ellipse(ctx, 260, 157 + h * 0.4, w * 0.55, Math.max(1, h * tongue * 0.35), "#d98b93");
  }
}
