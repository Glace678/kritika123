// 【模块职责】用既有电影相机和标签库拍摄两个自建的几何展厅；不读或改变游戏。
// 【上游入口与下游输出】固定几何/双展品位置，输出每帧真实原生位置、16扫掠、标签和耗时。
// 【线程模型与不变量】单写相机；失败帧保持失败，不伪造位姿。
// 【安全修改指南】几何只为摄影展厅，不能据此推知原地图或实机运行结果。
#include "zenith_bridge.h"
#include <algorithm>
#include <array>
#include <chrono>
#include <cmath>
#include <iomanip>
#include <iostream>
#include <numbers>
#include <vector>
using Box = std::array<double, 6>;
using Verts = std::vector<double>;
using Indices = std::vector<uint32_t>;
using Clock = std::chrono::steady_clock;
static constexpr int W = 960, H = 540, L = 64, N = 144;
static void box(const Box &b, Verts &v, Indices &t) {
  const auto base = uint32_t(v.size() / 3);
  for (int i = 0; i < 8; i++) {
    for (int axis = 0; axis < 3; axis++) {
      v.push_back(b[2 * axis + ((i >> axis) & 1)]);
    }
  }
  constexpr int face[6][4] = {{0, 1, 2, 3}, {4, 5, 6, 7}, {0, 1, 4, 5},
                              {2, 3, 6, 7}, {0, 2, 4, 6}, {1, 3, 5, 7}};
  for (auto &f : face) {
    for (auto k : {0, 1, 2, 1, 2, 3}) {
      t.push_back(base + f[k]);
    }
  }
}
static std::vector<Box> plan(int room) {
  std::vector<Box> b{{-8, 8, -.4, -.1, -8, 8}, {-8, 8, -.1, 4.2, 7.3, 7.5}};
  if (room == 1) {
    b.push_back({-5, 5, -.1, 3., -2.9, -2.7});
    b.push_back({-2.3, -1.9, -.1, 3.1, -2.0, 1.2});
    b.push_back({2.0, 2.35, -.1, 3.2, -.8, -.4});
  }
  return b;
}
static KpuCameraControl controls(int f) {
  const double t = 2 * std::numbers::pi * f / N;
  KpuCameraControl c{{-.45 + .22 * std::sin(t), 1.25, 0},
                     {.53, 1.55, .13 * std::cos(t)},
                     t,
                     -.14,
                     4.1,
                     .18,
                     10.,
                     1.34,
                     16. / 9,
                     .32,
                     1. / 60.,
                     0};
  return c;
}
static void labels(int frame, const KpuCameraFrame &now) {
  const double end = frame * .027;
  std::array<KpuHudLabel, L> list{};
  std::array<uint64_t, L> numbers{};
  for (int i = 0; i < L; i++) {
    auto &l = list[i];
    l.serial = i + 1;
    l.style = i % 5;
    l.lifetime = 1.;
    l.age = .16;
    l.scale = 1.;
    const double ang = i * .54 + end;
    l.anchor[0] = now.primary[0] * W + 35 * std::cos(ang);
    l.anchor[1] = now.primary[1] * H + 21 * std::sin(ang);
    l.center[0] = l.anchor[0];
    l.center[1] = l.anchor[1];
    l.size[0] = 25;
    l.size[1] = 12;
    numbers[i] = i + 1;
  }
  const auto begin = Clock::now();
  const int code = kpu_hud_relax(list.data(), L, W, H);
  const auto ns =
      std::chrono::duration_cast<std::chrono::nanoseconds>(Clock::now() - begin)
          .count();
  std::array<KpuHudSprite, 3 * L> sprites{};
  const int quads = code == 1 ? kpu_hud_batch(list.data(), numbers.data(), L,
                                              sprites.data(), sprites.size())
                              : 0;
  std::cout << "H " << code << ' ' << ns << ' ' << quads;
  if (code == 1) {
    for (const auto &l : list) {
      std::cout << ' ' << l.center[0] << ' ' << l.center[1] << ' ' << l.scale;
    }
  }
  std::cout << '\n';
}
template <class S> static void sequence(const S &xs) {
  for (auto v : xs) {
    std::cout << ' ' << v;
  }
}
static void snapshot(KpuCameraScene *room, int f, KpuCameraPose &p) {
  auto c = controls(f);
  KpuCameraFrame out{};
  const int status = kpu_camera_step(room, &c, &p, &out);
  std::cout << "F " << f << ' ' << status;
  if (status != 1) {
    std::cout << '\n';
    return;
  }
  sequence(p.eye);
  sequence(out.pivot);
  sequence(out.forward);
  sequence(out.primary);
  sequence(out.secondary);
  sequence(c.first);
  sequence(c.second);
  std::cout << ' ' << out.fov_x << ' ' << p.length << ' ' << out.desired << ' '
            << out.flags << ' ' << out.casts << ' ' << out.tests;
  sequence(out.whiskers);
  std::cout << '\n';
  labels(f, out);
}
static bool movie(int n) {
  auto boxes = plan(n);
  Verts v;
  Indices i;
  std::cout << "R " << n << '\n';
  for (const auto &b : boxes) {
    box(b, v, i);
    std::cout << "B";
    sequence(b);
    std::cout << '\n';
  }
  KpuCameraGeometry geom{v.data(),
                         i.data(),
                         uint32_t(v.size() / 3),
                         uint32_t(i.size() / 3),
                         nullptr,
                         0,
                         0,
                         0,
                         0};
  auto scene = kpu_camera_create(&geom);
  if (!scene) {
    return false;
  }
  KpuCameraPose p{};
  for (int f = 0; f < N; f++) {
    snapshot(scene, f, p);
  }
  kpu_camera_release(scene);
  return true;
}
int main() {
  std::cout << std::setprecision(14) << "P18_CAMERA_GALLERY_V1\n";
  return movie(0) && movie(1) ? 0 : 1;
}
