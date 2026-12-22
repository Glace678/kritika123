// 【模块职责】计算自有三角地面的射线命中和腿部地面对齐。
// 【上游入口与下游输出】地面与角色姿态通过第二版导出接口交换位置数据。
// 【线程模型与不变量】使用调用方提供的三角面和输出缓冲，不改输入模型。
// 【安全修改指南（供人类与轻量 AI 阅读）】测试坡面、无交点和贴地的腿部姿态。
// 原创二维地表竖直射线与三维双骨 IK。每次两条腿分开求解，但先求共同骨盆修正。
#include "zenith_ground_v2.h"
#include "../zenith/physics/vectors.hpp"
#include <array>
#include <limits>
using V = zenith::physics::Vector;
namespace {
V read(const double *v) { return {v[0], v[1], v[2]}; }
void write(double *out, V v) {
  out[0] = v.x;
  out[1] = v.y;
  out[2] = v.z;
}
bool finite(V a) {
  return std::isfinite(a.x) && std::isfinite(a.y) && std::isfinite(a.z) &&
         a.maxAbs() < 1.e6;
}
V unit(V a) {
  const double l = a.norm();
  return l > 1e-12 ? a * (1 / l) : V{};
}
bool hit(const double *vs, double x, double z, KzgGroundHit &h) {
  const V a = read(vs), b = read(vs + 3), c = read(vs + 6);
  if (!finite(a) || !finite(b) || !finite(c)) {
    return false;
  }
  const V u = b - a, v = c - a;
  const double det = u.x * v.z - u.z * v.x;
  if (std::abs(det) < 1e-13) {
    return false;
  }
  const double px = x - a.x, pz = z - a.z;
  const double s = (px * v.z - pz * v.x) / det, t = (u.x * pz - u.z * px) / det;
  if (s < -1e-10 || t < -1e-10 || s + t > 1 + 1e-10) {
    return false;
  }
  const double y = a.y + s * u.y + t * v.y;
  if (y <= h.height) {
    return false;
  }
  V normal = unit(u.cross(v));
  if (normal.y < 0) {
    normal = normal * (-1);
  }
  h.height = y;
  write(h.normal, normal);
  return true;
}
struct Source {
  V hip, knee, ankle, target, up;
  double upper, lower;
  bool plant;
  explicit Source(const KzgLeg &s)
      : hip(read(s.hip)), knee(read(s.knee)), ankle(read(s.ankle)),
        target(read(s.target)), up(unit(read(s.up))),
        upper((hip - knee).norm()), lower((knee - ankle).norm()),
        plant(s.planted != 0) {}
  bool valid() const {
    return finite(hip) && finite(knee) && finite(ankle) && finite(target) &&
           finite(up) && up.y > 0 && upper > 1e-5 && lower > 1e-5;
  }
  double drop() const {
    if (!plant) {
      return 0;
    }
    const double dx = hip.x - target.x, dz = hip.z - target.z,
                 maxd = upper + lower;
    const double reach =
        std::sqrt(std::max(0., maxd * maxd - dx * dx - dz * dz));
    return std::min(0., target.y + reach - hip.y);
  }
};
void sole(V n, double *q) {
  const double s = std::sqrt(2 * (1 + n.y));
  q[0] = s / 2;
  q[1] = n.z / s;
  q[2] = 0;
  q[3] = -n.x / s;
}
void solve(const Source &s, double dy, KzgSolved &o) {
  const V shift{0, dy, 0};
  const V hip = s.hip + shift;
  write(o.hip, hip);
  o.sole_wxyz[0] = 1;
  if (!s.plant) {
    write(o.knee, s.knee + shift);
    write(o.ankle, s.ankle + shift);
    o.reached = 1;
    return;
  }
  const V direction = unit(s.target - hip);
  const double requested = (s.target - hip).norm();
  const V d = direction.norm() > 0 ? direction : V{0, -1, 0};
  const double length =
      std::clamp(requested, std::max(1e-9, std::abs(s.upper - s.lower)),
                 s.upper + s.lower);
  V bend = s.knee - s.hip;
  bend = bend - d * bend.dot(d);
  if (bend.norm() < 1e-8) {
    V fallback = std::abs(d.z) < .8 ? V{0, 0, 1} : V{1, 0, 0};
    bend = fallback - d * fallback.dot(d);
  }
  const double along =
      (s.upper * s.upper - s.lower * s.lower + length * length) / (2 * length);
  const double across =
      std::sqrt(std::max(0., s.upper * s.upper - along * along));
  write(o.knee, hip + d * along + unit(bend) * across);
  V ankle = hip + d * length;
  write(o.ankle, ankle);
  o.error = (ankle - s.target).norm();
  o.reached = o.error < 1e-7;
  sole(s.up, o.sole_wxyz);
}
} // namespace
extern "C" int kzg_ground_ray(const double *src, uint32_t n, double x, double z,
                              KzgGroundHit *out) {
  if (!src || !out || !n || n > 8192 || !std::isfinite(x) || !std::isfinite(z)) {
    return 0;
  }
  KzgGroundHit h{};
  h.height = -std::numeric_limits<double>::infinity();
  for (uint32_t i = 0; i < n; i++) {
    if (hit(src + 9 * i, x, z, h)) {
      h.triangle = i;
    }
  }
  if (!std::isfinite(h.height)) {
    return 0;
  }
  *out = h;
  return 1;
}
extern "C" int kzg_legs(const KzgLeg *pair, KzgSolved *out, double *offset) {
  if (!pair || !out || !offset) {
    return 0;
  }
  std::array<Source, 2> legs{Source(pair[0]), Source(pair[1])};
  if (!legs[0].valid() || !legs[1].valid()) {
    return 0;
  }
  const double dy = std::min(legs[0].drop(), legs[1].drop());
  KzgSolved local[2]{};
  for (int i = 0; i < 2; i++) {
    solve(legs[i], dy, local[i]);
  }
  out[0] = local[0];
  out[1] = local[1];
  *offset = dy;
  return 1;
}
