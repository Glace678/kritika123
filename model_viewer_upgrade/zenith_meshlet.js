/* 【模块职责】对原创闭合样例建立小法线锥，保守跳过完全背向的三角簇。
 * 【上游入口与下游输出】工坊只传可信样例的三角数据；重排索引保持原三角顺序。
 * 【线程模型与不变量】每次用裁剪前物体几何建锥，任何掠射边簇均不剔除。
 * 【安全修改指南】禁止把闭合样例结论用于开放曲面、蒙皮或不透明性未经确认的原版材质。
 */
'use strict';

const MAX_FACES = 32;
const MARGIN = 0.15;

function direction(a) {
  const length = Math.hypot(...a);
  if (length === 0) {
    throw Error('Unfit authored meshlet face');
  }
  return a.map(value => value / length);
}

function normal(pos, ids, at) {
  const a = 3 * ids[at];
  const b = 3 * ids[at + 1];
  const c = 3 * ids[at + 2];
  const edges = [b, c].map(vertex => [0, 1, 2].map(index => pos[vertex + index] - pos[a + index]));
  const [[x, y, z], [u, v, w]] = edges;
  return direction([y * w - z * v, z * u - x * w, x * v - y * u]);
}

function dot(a, b) {
  return a[0] * b[0] + a[1] * b[1] + a[2] * b[2];
}

function bucket(n) {
  const alpha = Math.floor((Math.atan2(n[1], n[0]) + Math.PI) * 12 / Math.PI);
  const elevation = Math.floor((Math.asin(n[2]) + Math.PI / 2) * 12 / Math.PI);
  return alpha + 25 * elevation;
}

function cone(rows) {
  const sum = [0, 0, 0];
  for (const [, vec] of rows) {
    for (let axis = 0; axis < 3; ++axis) {
      sum[axis] += vec[axis];
    }
  }
  const axis = direction(sum);
  const minimum = Math.min(...rows.map(([, vec]) => dot(axis, vec)));
  const cos = Math.max(0, minimum - 1e-12);
  return {axis, cos, sin: Math.sqrt(1 - cos * cos), faces: rows.map(([face]) => face)};
}

function facingAway(part, look) {
  const cosine = Math.max(-1, Math.min(1, dot(part.axis, look)));
  if (cosine >= 0) {
    return false;
  }
  const upper = part.cos * cosine + part.sin * Math.sqrt(1 - cosine * cosine);
  return upper < -MARGIN;
}

export class DemoMeshlets {
  constructor(positions, indices) {
    this.indices = indices;
    this.scratch = new Uint16Array(indices.length);
    this.keep = new Uint8Array(indices.length / 3);
    this.clusters = [];
    const bins = new Map();
    for (let i = 0; i < indices.length; i += 3) {
      const n = normal(positions, indices, i);
      const id = bucket(n);
      const rows = bins.get(id) || [];
      rows.push([i / 3, n]);
      bins.set(id, rows);
    }
    for (const rows of bins.values()) {
      for (let i = 0; i < rows.length; i += MAX_FACES) {
        this.clusters.push(cone(rows.slice(i, i + MAX_FACES)));
      }
    }
  }

  visible(yaw, pitch) {
    const c = Math.cos(pitch);
    const look = [-Math.sin(yaw) * c, Math.sin(pitch), Math.cos(yaw) * c];
    this.keep.fill(1);
    let skipped = 0;
    for (const part of this.clusters) {
      if (!facingAway(part, look)) {
        continue;
      }
      skipped++;
      for (const face of part.faces) {
        this.keep[face] = 0;
      }
    }
    let count = 0;
    for (let face = 0; face < this.keep.length; ++face) {
      if (!this.keep[face]) {
        continue;
      }
      const source = face * 3;
      this.scratch[count++] = this.indices[source];
      this.scratch[count++] = this.indices[source + 1];
      this.scratch[count++] = this.indices[source + 2];
    }
    return {indices: this.scratch.subarray(0, count), skipped};
  }
}
