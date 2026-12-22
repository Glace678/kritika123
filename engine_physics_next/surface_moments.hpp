// 【模块职责】求闭合表面的体积积分、惯量及盖面坐标。
// 【上游入口与下游输出】剖面细节查询按需读取几何积分与盖面基底。
// 【线程模型与不变量】积分随有向表面累积，不改变输入网格顺序。
// 【安全修改指南（供人类与轻量 AI 阅读）】检查已知体积、平移和反向面的符号。
// 用局部参考点与带符号四面体累加均匀实体体积、一二阶矩。与碰撞、打击和网络均无关。
#pragma once
#include "zenith_slice_v2.h"
#include <algorithm>
#include <array>
#include <cmath>
#include <limits>
namespace kzs {
using V = std::array<long double, 3>;
using M = std::array<V, 3>;
inline V rel(const double *p, const double *o) {
  return {p[0] - o[0], p[1] - o[1], p[2] - o[2]};
}
inline V plus(V a, V b) { return {a[0] + b[0], a[1] + b[1], a[2] + b[2]}; }
inline V cross(V a, V b) {
  return {a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2],
          a[0] * b[1] - a[1] * b[0]};
}
inline long double dot(V a, V b) {
  return a[0] * b[0] + a[1] * b[1] + a[2] * b[2];
}
struct Integral {
  long double mass = 0;
  V first{};
  M prod{};
  void add(V a, V b, V c) {
    const long double w = dot(a, cross(b, c)) / 6;
    const V s = plus(plus(a, b), c);
    mass += w;
    for (int i = 0; i < 3; i++) {
      first[i] += w * s[i] / 4;
      for (int j = 0; j < 3; j++) {
        prod[i][j] +=
            w * (s[i] * s[j] + a[i] * a[j] + b[i] * b[j] + c[i] * c[j]) / 20;
      }
    }
  }
  bool finish(const double *origin, KzsSurfaceDetails &r) const {
    if (!(mass > 0)) {
      return false;
    }
    M centered{};
    for (int i = 0; i < 3; i++) {
      r.center[i] = origin[i] + static_cast<double>(first[i] / mass);
      for (int j = 0; j < 3; j++) {
        centered[i][j] = prod[i][j] - first[i] * first[j] / mass;
      }
    }
    const long double trace = centered[0][0] + centered[1][1] + centered[2][2];
    for (int i = 0; i < 3; i++) {
      for (int j = 0; j < 3; j++) {
        r.inertia[3 * i + j] =
            static_cast<double>((i == j ? trace : 0) - centered[i][j]);
      }
    }
    r.volume = static_cast<double>(mass);
    return true;
  }
};
inline V axis(const double *p) { return {p[0], p[1], p[2]}; }
struct CapFrame {
  V u, v;
  const double *o;
  explicit CapFrame(const KpuSliceView &a)
      : u(axis(a.cap_tangent)), v(cross(axis(a.cap_normal), u)),
        o(a.vertices[a.triangles[a.cap_begin].v[0]].xyz) {}
  std::array<double, 2> at(const double *p) const {
    const V local = rel(p, o);
    return {static_cast<double>(dot(local, u)),
            static_cast<double>(dot(local, v))};
  }
  void grow(const double *p, KzsSurfaceDetails &r) const {
    const auto uv = at(p);
    for (int i = 0; i < 2; i++) {
      r.uv_min[i] = std::min(r.uv_min[i], uv[i]);
      r.uv_max[i] = std::max(r.uv_max[i], uv[i]);
    }
  }
};
inline void capface(const KpuSliceView &a, const KpuSurfaceFace &f,
                    const CapFrame &frame, KzsSurfaceDetails &r) {
  const double *pa = a.vertices[f.v[0]].xyz;
  const double *pb = a.vertices[f.v[1]].xyz;
  const double *pc = a.vertices[f.v[2]].xyz;
  r.cap_area += static_cast<double>(
                    dot(axis(a.cap_normal), cross(rel(pb, pa), rel(pc, pa)))) /
                2;
  frame.grow(pa, r);
  frame.grow(pb, r);
  frame.grow(pc, r);
}
inline bool details(const KpuSliceView &a, KzsSurfaceDetails &r) {
  const double *origin = a.vertices[0].xyz;
  const CapFrame frame(a);
  Integral sums;
  for (int i = 0; i < 2; i++) {
    r.uv_min[i] = std::numeric_limits<double>::infinity();
    r.uv_max[i] = -r.uv_min[i];
  }
  for (uint32_t i = 0; i < a.triangle_count; i++) {
    const auto &f = a.triangles[i];
    sums.add(rel(a.vertices[f.v[0]].xyz, origin),
             rel(a.vertices[f.v[1]].xyz, origin),
             rel(a.vertices[f.v[2]].xyz, origin));
    if (i >= a.cap_begin) {
      capface(a, f, frame, r);
    }
  }
  return sums.finish(origin, r) && r.cap_area > 0;
}
} // namespace kzs
