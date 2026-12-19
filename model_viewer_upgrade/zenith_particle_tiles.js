/* 【模块职责】为首方预览建立16×16像素瓦片预算，留住必需视觉信息后再接纳远景粒子。
 * 【上游入口与下游输出】实际内部分辨率、点精灵观察投影与权重；输出可提交顶点的紧凑数组。
 * 【线程模型与不变量】逐帧单线程复用计数数组，近景/高优先粒子不裁剪，预算只限低优先粒子。
 * 【安全修改指南】用保守矩形估算覆盖；不能当作测得的GPU混合层数或原版Boss预警清晰度。 */
const TILE = 16;

function clipped(x, y, radius, width, height) {
  return {
    left: Math.max(0, Math.floor(x - radius)),
    right: Math.min(width, Math.ceil(x + radius)),
    bottom: Math.max(0, Math.floor(y - radius)),
    top: Math.min(height, Math.ceil(y + radius)),
  };
}

function overlap(start, end, tile) {
  return Math.max(0, Math.min(end, (tile + 1) * TILE) - Math.max(start, tile * TILE));
}

export class ParticleTiles {
  begin(width, height, layers) {
    const tileColumns = Math.ceil(width / TILE);
    const tileRows = Math.ceil(height / TILE);
    const length = tileColumns * tileRows;
    this.width = width;
    this.height = height;
    this.columns = tileColumns;
    if (!this.load || this.load.length !== length) {
      this.load = new Uint32Array(length);
    } else {
      this.load.fill(0);
    }
    this.limit = layers * TILE * TILE;
  }

  check(box, publish, essential) {
    const firstRow = Math.floor(box.bottom / TILE);
    const endRow = Math.ceil(box.top / TILE);
    const firstColumn = Math.floor(box.left / TILE);
    const endColumn = Math.ceil(box.right / TILE);
    for (let row = firstRow; row < endRow; row++) {
      const rowPixels = overlap(box.bottom, box.top, row);
      for (let column = firstColumn; column < endColumn; column++) {
        const index = row * this.columns + column;
        const cost = rowPixels * overlap(box.left, box.right, column);
        if (!essential && this.load[index] + cost > this.limit) {
          return false;
        }
        if (publish) {
          this.load[index] += cost;
        }
      }
    }
    return true;
  }

  accept(x, y, radius, essential) {
    const box = clipped(x, y, radius, this.width, this.height);
    if (box.left >= box.right || box.bottom >= box.top) {
      return essential;
    }
    if (!essential && !this.check(box, false, false)) {
      return false;
    }
    return this.check(box, true, essential);
  }
}

function layersFor(scale) {
  if (scale >= .93) {
    return 24;
  }
  if (scale >= .78) {
    return 14;
  }
  return 6;
}

export function fillSparks(tiles, source, output, close, far, seconds, scale, width, height) {
  const layers = layersFor(scale);
  tiles.begin(width, height, layers);
  let used = 0;
  for (let i = 0; i < close + far; i++) {
    const index = i * 3;
    const z = source[index + 2];
    const time = source[index + 1] + seconds * .19 + z * .4;
    const cycle = time - Math.floor(time);
    const x = source[index] + .033 * Math.sin(seconds + z * 19);
    const y = cycle * 1.85 - .925;
    // 与已编译的 shader 相同的点精灵中心与尺寸；加一个像素抵消浮点量化差异。
    const pointRadius = .5 * Math.max(1, scale * (1.5 + cycle * 3)) + 1;
    if (!tiles.accept((x + 1) * width * .5, (y + 1) * height * .5, pointRadius, i < close)) {
      continue;
    }
    output[used++] = source[index];
    output[used++] = source[index + 1];
    output[used++] = z;
  }
  return {count: used / 3, layers};
}
