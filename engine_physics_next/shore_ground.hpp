// 【模块职责】维护软地印迹和芦苇网格。
// 【上游入口与下游输出】世界坐标转换为固定环形网格，供展景查询和更新。
// 【线程模型与不变量】环形缓冲滑动时先清掉新进入视野的条带。
// 【安全修改指南（供人类与轻量 AI 阅读）】测试跨负坐标、横纵滚动和重访旧区域。
// 软地环形印迹和芦苇。世界坐标映射到固定 256² 存储；新进入的带状行/列先清空。
#pragma once
#include "zenith_world_v2.h"
#include <algorithm>
#include <array>
#include <cmath>
namespace shore {
struct Marks {
  static constexpr int side = 256;
  static constexpr double cells = 24.;
  std::array<float, side * side> depth{};
  int x0 = -128, z0 = -128;
  uint32_t count{};
  static int pixel(double v) { return static_cast<int>(std::floor(v * cells)); }
  static int slot(int x, int z) {
    return (static_cast<unsigned>(x) & 255u) + 256 * (static_cast<unsigned>(z) & 255u);
  }
  void center(double x, double z) {
    const int nx = pixel(x) - 128, nz = pixel(z) - 128;
    if (std::abs(nx - x0) >= side || std::abs(nz - z0) >= side) {
      depth.fill(0);
    } else {
      clearX(nx);
      clearZ(nx, nz);
    }
    x0 = nx;
    z0 = nz;
  }
  void clearX(int nx) {
    const int lo = std::min(nx, x0) + (nx > x0 ? side : 0);
    for (int x = lo; x < lo + std::abs(nx - x0); ++x) {
      for (int z = z0; z < z0 + side; ++z) {
        depth[slot(x, z)] = 0;
      }
    }
  }
  void clearZ(int nx, int nz) {
    const int lo = std::min(nz, z0) + (nz > z0 ? side : 0);
    for (int z = lo; z < lo + std::abs(nz - z0); ++z) {
      for (int x = nx; x < nx + side; ++x) {
        depth[slot(x, z)] = 0;
      }
    }
  }
  void stamp(double x, double z, double strength) {
    const int ix = pixel(x), iz = pixel(z);
    for (int b = -4; b <= 4; ++b) {
      for (int a = -3; a <= 3; ++a) {
        const double w = 1. - a * a / 8. - b * b / 18.;
        if (w > 0) {
          auto &h = depth[slot(ix + a, iz + b)];
          h = std::max(h, float(w * strength));
        }
      }
    }
    ++count;
  }
  float at(double x, double z) const {
    const int i = pixel(x), j = pixel(z);
    if (i < x0 || j < z0 || i >= x0 + side || j >= z0 + side) {
      return 0;
    }
    return depth[slot(i, j)];
  }
};
struct Reeds {
  struct Rod {
    double x{}, z{}, vx{}, vz{};
  };
  std::array<Rod, KW2_REEDS> p{};
  template <class Flow>
  void advance(double x, double z, double vx, double vz, double wind,
               const Flow &flow) {
    constexpr double dt = 1. / 60.;
    for (int k = 0; k < KW2_REEDS; ++k) {
      const double a = 3.9 + (k % 8) * .42, b = 4.35 + (k / 8) * .42;
      const double dist = std::hypot(x - a, z - b),
                   touch = std::max(0., 1. - dist / .72);
      const auto water = flow(a, b);
      auto &s = p[k];
      s.vx += (wind + water.first * 2 + touch * (vx * 8 + (a - x) * 20) -
               50 * s.x - 8 * s.vx) *
              dt;
      s.vz += (water.second * 2 + touch * (vz * 8 + (b - z) * 20) - 50 * s.z -
               8 * s.vz) *
              dt;
      s.x += s.vx * dt;
      s.z += s.vz * dt;
    }
  }
};
} // namespace shore
