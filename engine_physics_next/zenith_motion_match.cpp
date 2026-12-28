// 【模块职责】从动作样本中寻找代价最小的匹配帧。
// 【上游入口与下游输出】查询把目标姿态交给分枝限界搜索，返回片段和帧。
// 【线程模型与不变量】等价代价按片段、帧顺序裁决，避免结果随树遍历变化。
// 【安全修改指南（供人类与轻量 AI 阅读）】用穷举参照复核近邻结果和相同代价的顺序。
/* 索引只在创建时分配；查询用平衡树栈和精确分枝限界，代价相同按 clip、frame
 * 唯一裁决。 */
#include "zenith_motion_match.h"
#include <algorithm>
#include <array>
#include <cmath>
#include <limits>
#include <memory>
#include <new>
#include <numeric>
#include <utility>
#include <vector>

namespace {
using Vec = std::array<double, P18_MM_DIMS>;
struct Pose {
  Vec v;
  uint32_t clip, frame;
};
struct Node {
  int pose, left, right, axis;
};
bool key_lt(const Pose &a, const Pose &b) {
  return std::pair(a.clip, a.frame) < std::pair(b.clip, b.frame);
}
bool input(const float *src, const Vec &inv, Vec &dst) {
  if (!src) {
    return false;
  }
  for (int i = 0; i < P18_MM_DIMS; i++) {
    if (!std::isfinite(src[i])) {
      return false;
    }
    dst[i] = src[i] * inv[i];
  }
  return true;
}
double distance(const Vec &a, const Vec &b) {
  double cost = 0;
  for (int i = 0; i < P18_MM_DIMS; i++) {
    const double diff = a[i] - b[i];
    cost += diff * diff;
  }
  return cost;
}
int split_axis(const std::vector<Pose> &poses, const std::vector<int> &order,
               int lo, int hi) {
  Vec lower = poses[order[lo]].v, upper = lower;
  for (int i = lo + 1; i < hi; i++) {
    for (int d = 0; d < P18_MM_DIMS; d++) {
      lower[d] = std::min(lower[d], poses[order[i]].v[d]);
      upper[d] = std::max(upper[d], poses[order[i]].v[d]);
    }
  }
  int best = 0;
  for (int d = 1; d < P18_MM_DIMS; d++) {
    if (upper[d] - lower[d] > upper[best] - lower[best]) {
      best = d;
    }
  }
  return best;
}
} // namespace
struct P18Mm {
  Vec inv;
  std::vector<Pose> poses;
  std::vector<Node> nodes;
  int build(int lo, int hi, std::vector<int> &order) {
    if (lo == hi) {
      return -1;
    }
    const int mid = lo + (hi - lo) / 2, axis = split_axis(poses, order, lo, hi);
    auto by_axis = [&](int a, int b) {
      const auto x = poses[a].v[axis], y = poses[b].v[axis];
      if (x == y) {
        return key_lt(poses[a], poses[b]);
      }
      return x < y;
    };
    std::nth_element(order.begin() + lo, order.begin() + mid,
                     order.begin() + hi, by_axis);
    const int slot = static_cast<int>(nodes.size());
    nodes.push_back({order[mid], -1, -1, axis});
    const int left = build(lo, mid, order), right = build(mid + 1, hi, order);
    nodes[slot].left = left;
    nodes[slot].right = right;
    return slot;
  }
  void visit(int idx, const Vec &q, int &best, double &cost,
             uint32_t &visited) const {
    if (idx < 0) {
      return;
    }
    visited++;
    const auto &n = nodes[idx];
    const Pose &p = poses[n.pose];
    const double candidate = distance(p.v, q);
    if (candidate < cost || (candidate == cost && key_lt(p, poses[best]))) {
      cost = candidate;
      best = n.pose;
    }
    const double dx = q[n.axis] - p.v[n.axis];
    int near = n.left, far = n.right;
    if (dx > 0) {
      std::swap(near, far);
    }
    visit(near, q, best, cost, visited);
    if (dx * dx <= cost) {
      visit(far, q, best, cost, visited);
    }
  }
};
namespace {
bool populate(P18Mm &idx, const P18PoseRow *rows, uint32_t count,
              const float *divisors) {
  for (int d = 0; d < P18_MM_DIMS; d++) {
    if (!std::isfinite(divisors[d]) || divisors[d] <= 0) {
      return false;
    }
    idx.inv[d] = 1.0 / divisors[d];
  }
  idx.poses.resize(count);
  std::vector<int> order(count);
  idx.nodes.reserve(count);
  std::iota(order.begin(), order.end(), 0);
  for (uint32_t i = 0; i < count; i++) {
    auto &p = idx.poses[i];
    p.clip = rows[i].clip;
    p.frame = rows[i].frame;
    if (!input(rows[i].values, idx.inv, p.v)) {
      return false;
    }
  }
  std::sort(idx.poses.begin(), idx.poses.end(), key_lt);
  for (uint32_t i = 1; i < count; i++) {
    if (!key_lt(idx.poses[i - 1], idx.poses[i])) {
      return false;
    }
  }
  idx.build(0, static_cast<int>(count), order);
  return true;
}
} // namespace
P18Mm *p18_mm_create(const P18PoseRow *rows, uint32_t count,
                     const float *divisors) {
  if (!rows || !divisors || count == 0 || count > 262144) {
    return nullptr;
  }
  try {
    auto idx = std::make_unique<P18Mm>();
    if (!populate(*idx, rows, count, divisors)) {
      return nullptr;
    }
    return idx.release();
  } catch (const std::bad_alloc &) {
    return nullptr;
  }
}
void p18_mm_destroy(P18Mm *index) { delete index; }
int p18_mm_choose(const P18Mm *idx, uint32_t mode, const float *query,
                  P18PoseChoice *out) {
  if (mode != P18_MM_NONCOMBAT) {
    return 0;
  }
  Vec q;
  if (!idx || !out || !input(query, idx->inv, q)) {
    return -1;
  }
  int best = 0;
  double cost = std::numeric_limits<double>::infinity();
  uint32_t visited = 0;
  idx->visit(0, q, best, cost, visited);
  const auto &p = idx->poses[best];
  *out = {p.clip, p.frame, cost, visited};
  return 1;
}
