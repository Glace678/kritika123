/* 【模块职责】用同一透视相机投影作者 LOD0 包围盒，并以像素迟滞选档。
 * 【上游入口与下游输出】工坊透视参数与绘制缓冲尺寸；返回独立预览层号，不触原版绘制。
 * 【线程模型与不变量】只用经核验原档同构图包围盒，切换后的几何不会参与决策。
 * 【安全修改指南】必须与工坊着色器旋转、近面和镜头量纲一致；不推断原版硬件性能。 */
const boundaries = [480, 320, 200];
const hysteresis = .12;

function rotate(point, angles) {
  const [x, y, z] = point;
  const [yaw, pitch, roll] = angles;
  const u = Math.cos(yaw) * x + Math.sin(yaw) * z;
  const w = Math.cos(yaw) * z - Math.sin(yaw) * x;
  const v = Math.cos(pitch) * y - Math.sin(pitch) * w;
  return [Math.cos(roll) * u - Math.sin(roll) * v,
    Math.sin(roll) * u + Math.cos(roll) * v, Math.sin(pitch) * y + Math.cos(pitch) * w];
}

function corners(box) {
  const [low, high] = box;
  return [low[0], high[0]].flatMap(x =>
    [low[1], high[1]].flatMap(y => [low[2], high[2]].map(z => [x, y, z])));
}

export function projectedLodPixels(box, camera, width, height) {
  const {offset, angles, focal, orbit, near} = camera;
  const factor = focal * width / 36;
  const projected = [];
  for (const corner of corners(box)) {
    const world = corner.map((value, i) => value - offset[i]);
    const [x, y, z] = rotate(world, angles);
    const depth = orbit - z;
    if (depth <= near) {
      return Infinity;
    }
    // The shader multiplies y by width/height; converting NDC to pixels cancels that aspect.
    projected.push([x * factor / depth, y * factor / depth]);
  }
  const x = projected.map(row => row[0]);
  const y = projected.map(row => row[1]);
  return Math.max(Math.max(...x) - Math.min(...x), Math.max(...y) - Math.min(...y));
}

export function lodWithHysteresis(pixels, previous) {
  let level = previous;
  while (level > 0 && pixels > boundaries[level - 1] * (1 + hysteresis)) {
    --level;
  }
  while (level < boundaries.length && pixels < boundaries[level] * (1 - hysteresis)) {
    ++level;
  }
  return level;
}
