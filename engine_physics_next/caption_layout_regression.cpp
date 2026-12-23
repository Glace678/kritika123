// 【职责】通过正式 C ABI 检查字幕的视口内约束、无重叠与失败零写入。
// 【上下游】传入普通、金边、碰槽及重复序号；不复用排版器内部碰撞函数。
// 【不变量】每个成功图框均可读、无超界，拒绝时保留全部输入字节。
// 【复核】make caption-layout-regression OUT=...；延时阈值另用完整双房时间记录。
#include "zenith_bridge.h"
#include "../native_runtime_bridge/camera_director/golden_direction.hpp"
#include <array>
#include <cmath>
#include <cstdio>
#include <cstring>
#include <limits>
using Labels = std::array<KpuHudLabel, 64>;

static Labels crowded() {
  Labels a{};
  for (unsigned i = 0; i < a.size(); ++i) {
    auto &v = a[i];
    v.serial = 300000u + 16384u * i;
    v.style = i % 5 + (i % 2 ? 16 : 0);
    v.age = .16;
    v.lifetime = 1.;
    v.anchor[0] = 160. + (i % 4);
    v.anchor[1] = 90. + (i % 5);
    v.size[0] = 25.;
    v.size[1] = 12.;
  }
  return a;
}

static bool bounds(const KpuHudLabel &v, double width, double height) {
  const double x = v.size[0] * v.scale * .5;
  const double y = v.size[1] * v.scale * .5;
  return v.placed == 1 && v.center[0] - x >= 0 && v.center[0] + x <= width && v.center[1] - y >= 0 &&
         v.center[1] + y <= height;
}

static bool overlaps(const KpuHudLabel &a, const KpuHudLabel &b) {
  const double w = .5 * (a.size[0] * a.scale + b.size[0] * b.scale);
  const double h = .5 * (a.size[1] * a.scale + b.size[1] * b.scale);
  return std::abs(a.center[0] - b.center[0]) < w - 1e-9 && std::abs(a.center[1] - b.center[1]) < h - 1e-9;
}

static bool refuses(Labels test, double width, double height) {
  const auto before = test;
  return kpu_hud_relax(test.data(), test.size(), width, height) < 0 &&
         !std::memcmp(test.data(), before.data(), sizeof(test));
}

static bool agreesWithAnalyticDirection(std::uint32_t serial) {
  const auto value = zenith::golden::direction(serial);
  constexpr double goldenAngle = 2.39996322972865332;
  const long double phase = static_cast<long double>(goldenAngle) * serial;
  return std::abs(value.x - std::cos(phase)) < 1.5e-6 && std::abs(value.y - std::sin(phase)) < 1.5e-6 &&
         std::abs(std::hypot(value.x, value.y) - 1.) < 1.e-11;
}

static bool directionRange() {
  std::uint32_t sample = 12345;
  for (std::uint32_t i = 0; i < 8192; ++i) {
    sample = sample * 1664525u + 1013904223u;
    if (!agreesWithAnalyticDirection(i) || !agreesWithAnalyticDirection(sample)) {
      return false;
    }
  }
  return agreesWithAnalyticDirection(UINT32_MAX);
}

static bool rejectsInconsistentScale(KpuHudLabel valid) {
  std::uint64_t number = 7;
  KpuHudSprite sprite{};
  if (kpu_hud_batch(&valid, &number, 1, &sprite, 1) != 1 || sprite.glyph != 7) {
    return false;
  }
  auto original = sprite;
  for (double bad : {0., -1., valid.scale * 1.01, std::numeric_limits<double>::infinity(),
                     std::numeric_limits<double>::quiet_NaN()}) {
    auto changed = valid;
    changed.scale = bad;
    if (kpu_hud_batch(&changed, &number, 1, &sprite, 1) >= 0
        || std::memcmp(&sprite, &original, sizeof(sprite)) != 0) {
      return false;
    }
  }
  return true;
}

int main() {
  if (!directionRange()) {
    return 5;
  }
  auto labels = crowded();
  if (kpu_hud_relax(labels.data(), labels.size(), 640., 360.) != 1) {
    return 1;
  }
  for (unsigned i = 0; i < labels.size(); ++i) {
    if (!bounds(labels[i], 640., 360.)) {
      return 2;
    }
    for (unsigned j = 0; j < i; ++j) {
      if (overlaps(labels[i], labels[j])) {
        return 3;
      }
    }
  }
  if (!rejectsInconsistentScale(labels[1])) {
    return 6;
  }
  auto reordered = labels;
  std::swap(reordered[0], reordered[5]);
  if (kpu_hud_relax(reordered.data(), reordered.size(), 640., 360.) != 1) {
    return 7;
  }
  auto duplicate = reordered;
  duplicate.back().serial = duplicate[5].serial;
  if (!refuses(duplicate, 640., 360.) || !refuses(labels, 10., 10.)) {
    return 4;
  }
  std::puts("native captions: 64 styled serials, all pairs/bounds and atomic rejection pass");
}
