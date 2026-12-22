// 【模块职责】推进展景中漂浮在水面的分块软木。
// 【上游入口与下游输出】滨水世界使用闭合 Voronoi 单元的状态更新拼板。
// 【线程模型与不变量】仅在自建展景内模拟，不承担战斗伤害结算。
// 【安全修改指南（供人类与轻量 AI 阅读）】修改漂浮或连接后复查单元稳定及初始状态。
// 由已有闭 Voronoi
// 单元组成的漂浮软木拼板；只模拟展景，不是冲击、伤害或爆破模型。
#pragma once
#include "fracture.hpp"
#include <bit>
namespace shore {
struct Cork {
  struct Piece {
    double x, y, z, vx{}, vy{}, vz{};
  };
  ultra::Fracture source{};
  std::array<Piece, ultra::F> pieces{};
  std::array<unsigned, ultra::F> links{};
  uint32_t initial{}, broken{}, groups{1};
  double work{};
  Cork() {
    ultra::Random rng{419};
    const ultra::FractureBox box{{.48, .28, .48}, {.44, .25, .44}};
    source.split(rng, box);
    for (int i = 0; i < ultra::F; ++i) {
      auto &m = source.pieces[i];
      const auto v = m.rest;
      pieces[i] = {6. + v.x, .52 + v.y, 5.9 + v.z};
      links[i] = m.neighbors;
    }
    for (auto row : links) {
      initial += std::popcount(row);
    }
    initial /= 2;
  }
  void components() {
    unsigned unseen = (1u << ultra::F) - 1;
    groups = 0;
    while (unseen) {
      unsigned frontier = unseen & (~unseen + 1u);
      unseen ^= frontier;
      ++groups;
      while (frontier) {
        const int i = std::countr_zero(frontier);
        frontier &= frontier - 1;
        const unsigned fresh = links[i] & unseen;
        unseen ^= fresh;
        frontier |= fresh;
      }
    }
  }
  void clip(int i, int j) {
    auto &a = pieces[i], &b = pieces[j];
    const auto u = source.pieces[i].rest, v = source.pieces[j].rest;
    const double dx = b.x - a.x, dy = b.y - a.y, dz = b.z - a.z,
                 len = std::sqrt(dx * dx + dy * dy + dz * dz);
    const double rest =
        std::hypot(double(v.x - u.x), double(v.y - u.y), double(v.z - u.z));
    const double stretch = len - rest;
    if (stretch > .095 + .052 * rest) {
      links[i] &= ~(1u << j);
      links[j] &= ~(1u << i);
      ++broken;
      return;
    }
    if (len < 1e-8) {
      return;
    }
    const double gain = std::clamp(stretch * 60., -2., 2.) / (60. * len);
    a.vx += dx * gain;
    a.vy += dy * gain;
    a.vz += dz * gain;
    b.vx -= dx * gain;
    b.vy -= dy * gain;
    b.vz -= dz * gain;
  }
  template <class Water>
  void advance(bool tug, double ax, double az, const Water &surface) {
    const uint32_t before = broken;
    for (int i = 0; i < ultra::F; ++i) {
      for (int j = i + 1; j < ultra::F; ++j) {
        if (links[i] & (1u << j)) {
          clip(i, j);
        }
      }
    }
    const bool near = std::hypot(ax - 6., az - 5.9) < 2.5;
    for (int i = 0; i < ultra::F; ++i) {
      auto &p = pieces[i];
      const auto w = surface(p.x, p.z);
      const auto v = source.pieces[i].rest;
      const double lift = (tug && near && i == 0) ? 1.1 : 0.;
      const double accel = (w[0] + double(v.y) + lift - p.y) * 22. - p.vy * 5.;
      p.vy += accel / 60.;
      p.vx += (w[1] - p.vx) * .045;
      p.vz += (w[2] - p.vz) * .045;
      p.x += p.vx / 60.;
      p.y += p.vy / 60.;
      p.z += p.vz / 60.;
      work += std::abs(lift * p.vy) / 60.;
    }
    if (broken != before) {
      components();
    }
  }
};
} // namespace shore
