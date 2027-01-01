// 【职责】通过正式 C ABI 检查字幕的视口内约束、无重叠与失败零写入。
// 【上下游】传入普通、金边、碰槽及重复序号；不复用排版器内部碰撞函数。
// 【不变量】每个成功图框均可读、无超界，拒绝时保留全部输入字节。
// 【复核】make caption-layout-regression OUT=...；延时阈值另用完整双房时间记录。
#include "zenith_bridge.h"
#include "../native_runtime_bridge/camera_director/caption_atlas.hpp"
#include "../native_runtime_bridge/camera_director/golden_direction.hpp"
#include <algorithm>
#include <array>
#include <cmath>
#include <chrono>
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

static bool formatterReplacesPreviousNumber(const KpuHudLabel &label) {
  zenith::overlay::Text text;
  KpuHudSprite quads[4]{};
  text.format(907, true);
  if (text.length != 4) {
    return false;
  }
  text.quads(label, quads);
  if (quads[0].glyph != 10 || quads[1].glyph != 9 || quads[2].glyph != 0 || quads[3].glyph != 7) {
    return false;
  }
  text.format(4, false);
  if (text.length != 1) {
    return false;
  }
  text.quads(label, quads);
  return quads[0].glyph == 4 && quads[0].serial == label.serial;
}

static bool batchHonorsStableSerials(Labels labels) {
  // Two individually placed labels may be valid but cannot represent one active batch twice.
  std::array<std::uint64_t, 2> values{UINT64_MAX, 0};
  std::array<KpuHudSprite, 23> sprites{};
  labels[0].style |= 8;
  const auto compose = [&](std::uint32_t capacity) {
    return kpu_hud_batch(labels.data(), values.data(), values.size(), sprites.data(), capacity);
  };
  if (compose(22) != 22 || sprites[0].glyph != 10 || sprites[21].glyph != 0
      || sprites[0].serial != labels[0].serial || sprites[21].serial != labels[1].serial) {
    return false;
  }
  constexpr char maximum[] = "18446744073709551615";
  for (unsigned i = 0; i < 20; ++i) {
    if (sprites[i + 1].glyph != unsigned(maximum[i] - '0')) {
      return false;
    }
  }
  auto original = sprites;
  if (compose(21) != -2 || std::memcmp(&sprites, &original, sizeof(sprites)) != 0) {
    return false;
  }
  labels[1].serial = labels[0].serial;
  return compose(22) == -1 && std::memcmp(&sprites, &original, sizeof(sprites)) == 0;
}

static bool allBadgesFitThePublicLimit(Labels labels) {
  constexpr unsigned perLabel = 21;
  constexpr char maximum[] = "18446744073709551615";
  std::array<std::uint64_t, 64> values;
  values.fill(UINT64_MAX);
  for (auto &label : labels) {
    label.style |= 8;
  }
  std::array<KpuHudSprite, 64 * perLabel> sprites{};
  if (kpu_hud_batch(labels.data(), values.data(), labels.size(), sprites.data(), sprites.size()) != 1344) {
    return false;
  }
  for (unsigned i = 0; i < labels.size(); ++i) {
    const auto *first = &sprites[i * perLabel];
    for (unsigned offset = 0; offset < perLabel; ++offset) {
      const unsigned glyph = offset ? unsigned(maximum[offset - 1] - '0') : 10;
      if (first[offset].glyph != glyph || first[offset].serial != labels[i].serial) {
        return false;
      }
    }
  }
  return true;
}

// Two labels can fill the width (or height) exactly and remain separated along the other axis.
static bool singleLane(double width, double height, double boxWidth, double boxHeight) {
  std::array<KpuHudLabel, 2> labels{};
  for (unsigned i = 0; i < labels.size(); ++i) {
    auto &label = labels[i];
    label.serial = 12 * (i + 1);
    label.lifetime = 1.;
    label.size[0] = boxWidth;
    label.size[1] = boxHeight;
    label.anchor[0] = width / 2.;
    label.anchor[1] = height / 2.;
  }
  auto bad = labels;
  const auto original = bad;
  if (kpu_hud_relax(bad.data(), bad.size(), boxWidth - .25, boxHeight - .25) >= 0
      || std::memcmp(bad.data(), original.data(), sizeof(bad)) != 0) {
    return false;
  }
  return kpu_hud_relax(labels.data(), labels.size(), width, height) == 1
      && bounds(labels[0], width, height) && bounds(labels[1], width, height)
      && !overlaps(labels[0], labels[1]);
}

static bool tightLane(unsigned cols, unsigned rows, double boxWidth, double boxHeight) {
  const double width = cols * boxWidth + (cols - 1);
  const double height = rows * boxHeight + (rows - 1);
  const auto count = cols * rows;
  Labels labels{};
  for (unsigned i = 0; i < count; ++i) {
    auto &v = labels[i];
    v.serial = 12 * (i + 1);
    v.lifetime = 1.;
    v.anchor[0] = width / 2.;
    v.anchor[1] = height / 2.;
    v.size[0] = boxWidth;
    v.size[1] = boxHeight;
  }
  const auto before = labels;
  double smallerWidth = width;
  double smallerHeight = height;
  if (cols > 1) {
    smallerWidth = std::nextafter(width, 0.);
  } else {
    smallerHeight = std::nextafter(height, 0.);
  }
  if (kpu_hud_relax(labels.data(), count, smallerWidth, smallerHeight) >= 0
      || std::memcmp(labels.data(), before.data(), sizeof(labels)) != 0) {
    return false;
  }
  if (kpu_hud_relax(labels.data(), count, width, height) != 1) {
    return false;
  }
  for (unsigned i = 0; i < count; ++i) {
    if (!bounds(labels[i], width, height)) {
      return false;
    }
    for (unsigned j = 0; j < i; ++j) {
      const double dx = std::abs(labels[i].center[0] - labels[j].center[0]) - boxWidth;
      const double dy = std::abs(labels[i].center[1] - labels[j].center[1]) - boxHeight;
      if (std::max(dx, dy) < 1. - 1.e-12) {
        return false;
      }
    }
  }
  return true;
}

static bool tightSeatMatchesNearest(double x, double y, double expectedX, double expectedY) {
  std::array<KpuHudLabel, 6> labels{};
  for (unsigned i = 0; i < labels.size(); ++i) {
    auto &label = labels[i];
    label.serial = (i + 1) * 12;
    label.lifetime = 1.;
    label.size[0] = 10.;
    label.size[1] = 8.;
    label.anchor[0] = x;
    label.anchor[1] = y;
  }
  if (kpu_hud_relax(labels.data(), labels.size(), 32., 17.) != 1) {
    return false;
  }
  const auto &first = labels.front();
  std::printf("tight anchor %.2f,%.2f -> %.2f,%.2f; nearest %.2f,%.2f\\n",
              x, y, first.center[0], first.center[1], expectedX, expectedY);
  return first.center[0] == expectedX && first.center[1] == expectedY;
}

static bool tightSeatBoundaries() {
  // Centers are (5,16,27) by (4,13); exact halfway retains the original lower index.
  return tightSeatMatchesNearest(10.75, 4., 16., 4.)
      && tightSeatMatchesNearest(5., 8.75, 5., 13.)
      && tightSeatMatchesNearest(10.75, 8.75, 16., 13.)
      && tightSeatMatchesNearest(10.25, 8.25, 5., 4.)
      && tightSeatMatchesNearest(10.5, 8.5, 5., 4.);
}

static bool exactLastPixelColumn() {
  KpuHudLabel label{};
  label.serial = 12;
  label.lifetime = 1.;
  label.size[0] = 25.7;
  label.size[1] = 12.;
  label.anchor[0] = 83.15;
  label.anchor[1] = 20.;
  if (kpu_hud_relax(&label, 1, 96., 40.) != 1) {
    return false;
  }
  const std::uint64_t number = 123;
  std::array<KpuHudSprite, 3> glyphs{};
  if (kpu_hud_batch(&label, &number, 1, glyphs.data(), glyphs.size()) != 3) {
    return false;
  }
  const double left = label.center[0] - label.size[0] * label.scale * .5;
  const double right = label.center[0] + label.size[0] * label.scale * .5;
  std::printf("fractional caption: layout=%.17g glyph=%.17g physical end=%.0f\n",
              right, glyphs.back().rect[2], std::ceil(glyphs.back().rect[2]));
  return right == 96. && glyphs.front().rect[0] == left && glyphs.back().rect[2] == right
      && glyphs[0].rect[2] == glyphs[1].rect[0] && glyphs[1].rect[2] == glyphs[2].rect[0];
}

static bool validUnplacedTarget(double anchor, bool expected) {
  KpuHudLabel label{};
  label.serial = 12;
  label.lifetime = 1.;
  label.size[0] = 10.;
  label.size[1] = 8.;
  label.anchor[0] = anchor;
  label.center[0] = std::numeric_limits<double>::quiet_NaN();
  label.center[1] = std::numeric_limits<double>::infinity();
  const auto before = label;
  const int code = kpu_hud_relax(&label, 1, 640., 360.);
  if (expected) {
    return code == 1 && bounds(label, 640., 360.);
  }
  return code < 0 && std::memcmp(&label, &before, sizeof(label)) == 0;
}

static bool zeroForceClampingMatches() {
  KpuHudLabel fresh{};
  fresh.serial = 12;
  fresh.lifetime = 1.;
  fresh.size[0] = 10.;
  fresh.size[1] = 8.;
  fresh.anchor[0] = -0.;
  fresh.anchor[1] = -0.;
  auto placed = fresh;
  placed.placed = 1;
  placed.center[0] = -0.;
  placed.center[1] = -0.;
  if (kpu_hud_relax(&fresh, 1, 640., 360.) != 1
      || kpu_hud_relax(&placed, 1, 640., 360.) != 1) {
    return false;
  }
  return std::memcmp(&fresh, &placed, sizeof(fresh)) == 0
      && fresh.center[0] == 5. && fresh.center[1] == 4.;
}

static bool exactUnplacedNormBounds() {
  for (double anchor : {1000000., -1000000., 0., -0.}) {
    if (!validUnplacedTarget(anchor, true)) {
      return false;
    }
  }
  const double outside = std::nextafter(1000000., std::numeric_limits<double>::infinity());
  return validUnplacedTarget(outside, false) && validUnplacedTarget(-outside, false)
      && validUnplacedTarget(std::numeric_limits<double>::infinity(), false)
      && validUnplacedTarget(std::numeric_limits<double>::quiet_NaN(), false);
}

// This separately measures the public sprite-emission call, not the G19 relax timer.
static int measureBatch() {
  auto labels = crowded();
  if (kpu_hud_relax(labels.data(), labels.size(), 640., 360.) != 1) {
    return 1;
  }
  std::array<std::uint64_t, 64> values{};
  std::array<KpuHudSprite, 64 * 21> sprites{};
  for (unsigned frame = 0; frame < 288; ++frame) {
    int expected = 0;
    for (unsigned i = 0; i < values.size(); ++i) {
      values[i] = frame % 2 == 0 ? i + 1 : (frame + 1) * (i + 1) * 13;
      auto value = values[i];
      do {
        expected++;
        value /= 10;
      } while (value);
      expected += (labels[i].style & 8) != 0;
    }
    const auto start = std::chrono::steady_clock::now();
    int count = kpu_hud_batch(labels.data(), values.data(), labels.size(), sprites.data(), sprites.size());
    const auto elapsed = std::chrono::duration_cast<std::chrono::nanoseconds>(
        std::chrono::steady_clock::now() - start).count();
    if (count != expected || sprites[0].serial != labels[0].serial
        || sprites[count - 1].serial != labels.back().serial) {
      return 2;
    }
    std::printf("BATCH_NS %lld %d\n", static_cast<long long>(elapsed), count);
  }
  return 0;
}

int main(int argc, char **argv) {
  if (argc == 2 && std::strcmp(argv[1], "--batch-timing") == 0) {
    return measureBatch();
  }
  if (!exactUnplacedNormBounds() || !zeroForceClampingMatches()) {
    return 13;
  }
  std::puts("unplaced exact norm boundary, invalid center ignored only for a new label, rejection atomic");
  if (!tightSeatBoundaries()) {
    return 12;
  }
  if (!tightLane(2, 1, 25., 20.) || !tightLane(1, 2, 25., 20.)
      || !tightLane(3, 1, 25., 20.) || !tightLane(1, 3, 25., 20.)
      || !tightLane(2, 2, 25., 20.) || !tightLane(3, 2, 25.25, 20.5)) {
    return 11;
  }
  std::puts("six exact internal-gutter grids fit; one-ULP smaller refusals write nothing");
  if (!exactLastPixelColumn()) {
    return 10;
  }
  if (!singleLane(64., 100., 64., 12.) || !singleLane(100., 64., 12., 64.)) {
    return 9;
  }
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
  if (!formatterReplacesPreviousNumber(labels[0])) {
    return 14;
  }
  if (!allBadgesFitThePublicLimit(labels) || !batchHonorsStableSerials(labels)) {
    return 8;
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
