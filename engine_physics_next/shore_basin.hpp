// 【模块职责】推进封闭浅水盆地的水量和水平动量。
// 【上游入口与下游输出】滨水展景每帧把来访物体与水交换的冲量送入原浅水求解器。
// 【线程模型与不变量】水与物体所受的水平冲量方向相反。
// 【安全修改指南（供人类与轻量 AI 阅读）】用静止水面和同帧双向冲量检查守恒。
// 一块自编封闭浅水盆地。沿用工程原有限体积求解器，访客与水交换相反的水平冲量。
#pragma once
#include "../zenith/physics/shallow_water.hpp"
#include "zenith_world_v2.h"
#include <array>
#include <cmath>
namespace shore {
struct Basin {
  static constexpr int n = KW2_GRID;
  static constexpr double dx = .5, top = .94, mass = 62., rho = 1000.;
  std::array<KpuWaterCell, n * n> cells{};
  bool filled;
  double x = 5., z = 5.9, vx{}, vz{}, reaction{};
  explicit Basin(bool wet) : filled(wet) {
    for (int j = 0; j < n; ++j) {
      for (int i = 0; i < n; ++i) {
        auto &c = cells[j * n + i];
        c.bed = .10 + .055 * std::cos(.24 * i) * std::sin(.31 * j);
        c.h = filled ? top - c.bed : 0.;
      }
    }
  }
  static int cell(double pos) {
    return std::clamp(int(std::floor(pos / dx)), 0, n - 1);
  }
  auto &at(double a, double b) { return cells[cell(b) * n + cell(a)]; }
  const auto &at(double a, double b) const {
    return cells[cell(b) * n + cell(a)];
  }
  static std::array<double, 3> sampleCell(const KpuWaterCell &c) {
    const double inv = c.h > 1e-8 ? 1. / c.h : 0.;
    return {c.bed + c.h, c.hu * inv, c.hv * inv};
  }
  std::array<double, 3> sample(double a, double b) const {
    return sampleCell(at(a, b));
  }
  void micro(double wishx, double wishz) {
    constexpr double dt = 1. / 240.;
    auto &c = at(x, z);
    const auto w = sampleCell(c);
    const double fx = 1.65 * c.h * (w[1] - vx), fz = 1.65 * c.h * (w[2] - vz);
    vx += (4.5 * (wishx * 2.1 - vx) + fx) * dt;
    vz += (4.5 * (wishz * 2.1 - vz) + fz) * dt;
    const double gain = mass * dt / (rho * dx * dx);
    c.hu -= gain * fx;
    c.hv -= gain * fz;
    reaction += mass * dt * std::hypot(fx, fz);
    x = std::clamp(x + vx * dt, .9, 10.9);
    z = std::clamp(z + vz * dt, .9, 10.9);
  }
  bool advance() {
    return zenith::water::advance(cells.data(), n, n, dx, 1. / 60.);
  }
};
} // namespace shore
