// v2 只收严格跨越两侧的截面；切面接触、不相交为空，不凭固定 epsilon 制造薄片。
// 凸且无孔的轮廓允许线性中心扇；非凸/带孔按既有受约束耳切，不删共线拓扑顶点。
#pragma once
#include "../../engine_physics_next/zenith_bridge.h"
#include "cap_loops.hpp"
namespace zenith::mesh {
struct SectionRange {
  bool positive = false, negative = false;
  template <class Valid>
  bool classify(std::span<const KpuSurfaceVertex> verts, const double *p,
                std::vector<double> &dist, uint32_t &ties, Valid valid) {
    if (verts.empty()) {
      return false;
    }
    positive = false;
    negative = false;
    const long double norm = std::hypot(p[0], p[1], p[2]);
    double span = 0, maxCoord = 0, nearest = std::numeric_limits<double>::infinity();
    for (const auto &v : verts) {
      if (!valid(v)) {
        return false;
      }
      long double raw = -static_cast<long double>(p[3]);
      for (int j = 0; j < 3; j++) {
        raw += static_cast<long double>(p[j]) * v.xyz[j];
      }
      const double d = static_cast<double>(raw / norm);
      dist.push_back(d);
      positive |= d > 0;
      negative |= d < 0;
      if (d == 0) {
        ++ties;
      }
      else {
        nearest = std::min(nearest, std::abs(d));
      }
      for (int j = 0; j < 3; j++) {
        span = std::max(span, std::abs(v.xyz[j] - verts[0].xyz[j]));
        maxCoord = std::max(maxCoord, std::abs(v.xyz[j]));
      }
    }
    if (ties && positive && negative) {
      const double ulpFloor =
          16 * std::numeric_limits<double>::epsilon() * std::max(1.0, maxCoord);
      const double baseShift = std::min(nearest * .125, span * 1e-8);
      const double shift = std::min(nearest * .25, std::max(baseShift, ulpFloor));
      for (auto &d : dist) {
        d += shift;
      }
    }
    return true;
  }
};
inline bool convexFan(Cover &cover, const Loop &rim,
                      std::vector<KpuSurfaceVertex> &pool) {
  if (rim.size() < 12) {
    return false;
  }
  Flat middle{};
  KpuSurfaceVertex value{};
  for (size_t i = 0; i < rim.size(); i++) {
    const Index a = rim[(i + rim.size() - 1) % rim.size()], b = rim[i],
                c = rim[(i + 1) % rim.size()];
    if (turn(cover.xy[a], cover.xy[b], cover.xy[c]) < 0) {
      return false;
    }
    middle.u += cover.xy[b].u / rim.size();
    middle.v += cover.xy[b].v / rim.size();
    for (int j = 0; j < 3; j++) {
      value.xyz[j] += pool[b].xyz[j] / rim.size();
    }
    for (int j = 0; j < 2; j++) {
      value.uv[j] += pool[b].uv[j] / rim.size();
    }
  }
  for (size_t i = 0; i < rim.size(); i++) {
    if (turn(middle, cover.xy[rim[i]], cover.xy[rim[(i + 1) % rim.size()]]) <=
        0) {
      return false;
    }
  }
  const Index center = static_cast<Index>(pool.size());
  pool.push_back(value);
  cover.xy.push_back(middle);
  for (size_t i = 0; i < rim.size(); i++) {
    cover.caps.push_back({center, rim[i], rim[(i + 1) % rim.size()]});
  }
  return true;
}
} // namespace zenith::mesh
