// 【模块职责】按固定帧推进自有滨水世界的四个材料域。
// 【上游入口与下游输出】把水、浮体、地面等材料更新串在同一世界实例内。
// 【线程模型与不变量】只更新本实例；不打开或控制其他客户端。
// 【安全修改指南（供人类与轻量 AI 阅读）】用独立新世界核对重复运行及跨材料守恒。
// 自有滨水展景：四个材料域在一次固定帧中交换数据；不打开、写入或挂接商业客户端。
#include "zenith_world_v2.h"
#include "../zenith/physics/fabric_solver.hpp"
#include "shore_basin.hpp"
#include "shore_cork.hpp"
#include "shore_ground.hpp"
#include <array>
#include <bit>
#include <cmath>
#include <cstddef>
#include <memory>
#include <new>
namespace shore {
constexpr double rest[20][3] = {
    {0, .97, 0},       {0, 1.08, 0},      {0, 1.21, 0},     {0, 1.38, 0},
    {0, 1.50, 0},      {0, 1.67, 0},      {-.10, 1.43, 0},  {-.22, 1.40, 0},
    {-.38, 1.19, .02}, {-.46, 1.00, .06}, {.10, 1.43, 0},   {.22, 1.40, 0},
    {.38, 1.19, .02},  {.46, 1.00, .06},  {-.13, .92, 0},   {-.14, .51, .025},
    {-.13, .085, .02}, {.13, .92, 0},     {.14, .51, .025}, {.13, .085, .02}};
struct World {
  Basin water;
  Cork board;
  Marks mud;
  Reeds plants;
  zenith::fabric::Garment cloth{};
  KpuFabricFrame fabric{};
  Kw2View out{};
  double dx{}, dz{}, wet{};
  bool breeze{}, tug{};
  explicit World(bool pool) : water(pool) {
    auto p = dress(0);
    if (!cloth.bind(p)) {
      throw "invalid display form";
    }
    cloth.snapshot(fabric);
    mud.center(water.x, water.z);
    out.filled = pool;
    sync();
  }
  KpuFabricPose dress(double time) const {
    KpuFabricPose p{};
    const auto &cell = water.at(water.x, water.z);
    const auto current = Basin::sampleCell(cell);
    const double pace = std::min(1., std::hypot(water.vx, water.vz));
    const double wave = std::sin(time * 8.) * pace;
    for (int j = 0; j < 20; ++j) {
      p.landmarks[j][0] = rest[j][0] + water.x;
      p.landmarks[j][1] = cell.bed + rest[j][1];
      p.landmarks[j][2] = rest[j][2] + water.z;
    }
    p.landmarks[16][2] += .08 * wave;
    p.landmarks[19][2] -= .08 * wave;
    p.landmarks[9][2] -= .06 * wave;
    p.landmarks[13][2] += .06 * wave;
    p.wind[0] = (breeze ? 2.1 : 0.) * (1. - .55 * wet) + current[1] * wet;
    p.wind[1] = -.85 * wet;
    p.wind[2] = current[2] * wet;
    return p;
  }
  void soak() {
    double target = 0.;
    if (water.filled) {
      for (const auto &pos : fabric.xyz) {
        const double s = water.sample(pos[0], pos[2])[0];
        target += std::clamp((s - pos[1]) * 5., 0., 1.);
      }
      target /= KPU_FABRIC_NODES;
    }
    const double rate = target > wet ? .13 : .025;
    wet += (target - wet) * rate;
  }
  bool advance() {
    if (out.fault) {
      return false;
    }
    soak();
    KpuFabricPose poses[4];
    for (int k = 0; k < 4; ++k) {
      water.micro(dx, dz);
      poses[k] = dress((out.microsteps + k + 1) / 240.);
    }
    if (cloth.advance(poses, 4) != 1) {
      out.fault = 2;
      return false;
    }
    if (!water.advance()) {
      out.fault = 3;
      return false;
    }
    cloth.snapshot(fabric);
    const auto surface = [&](double x, double z) {
      return water.sample(x, z);
    };
    board.advance(tug, water.x, water.z, surface);
    plants.advance(water.x, water.z, water.vx, water.vz, breeze ? 2.1 : 0.,
                   [&](double x, double z) {
                     auto w = surface(x, z);
                     return std::pair{w[1], w[2]};
                   });
    mud.center(water.x, water.z);
    if (out.tick % 12 == 0 && std::hypot(water.vx, water.vz) > .04) {
      const double side = (out.tick / 12) % 2 ? .14 : -.14;
      mud.stamp(water.x + side, water.z, water.filled ? .045 : .075);
    }
    ++out.tick;
    out.microsteps += 4;
    sync();
    return true;
  }
  void waterView() {
    out.water_mass = 0.;
    out.wave = 0.;
    out.flow_energy = 0.;
    for (size_t i = 0; i < water.cells.size(); ++i) {
      auto &c = water.cells[i];
      out.water[i] = float(c.h);
      out.water_mass += c.h * Basin::dx * Basin::dx;
      if (c.h > 0) {
        out.wave = std::max(out.wave, std::abs(c.h + c.bed - Basin::top));
        out.flow_energy += (c.hu * c.hu + c.hv * c.hv) / (2 * c.h);
      }
    }
    out.contact_depth = water.at(water.x, water.z).h;
  }
  void landView() {
    out.reed_peak = 0.;
    out.print_peak = 0.;
    for (int k = 0; k < KW2_REEDS; ++k) {
      auto &p = plants.p[k];
      out.reed[k * 2] = float(p.x);
      out.reed[k * 2 + 1] = float(p.z);
      out.reed_peak = std::max(out.reed_peak, std::hypot(p.x, p.z));
    }
    for (int z = 0; z < KW2_CROP; ++z) {
      for (int x = 0; x < KW2_CROP; ++x) {
        const float d =
            mud.at(water.x + (x - 15.5) * .045, water.z + (z - 15.5) * .045);
        out.prints[z * KW2_CROP + x] = d;
        out.print_peak = std::max(out.print_peak, double(d));
      }
    }
  }
  void sync() {
    out.x = water.x;
    out.z = water.z;
    out.vx = water.vx;
    out.vz = water.vz;
    out.reaction = water.reaction;
    out.wet = wet;
    out.cloth_tip = fabric.xyz[KPU_FABRIC_PANEL - 1][1];
    out.stretch = fabric.stretch;
    out.broken = board.broken;
    out.bonds = board.initial;
    out.groups = board.groups;
    out.marks = mud.count;
    out.raft_volume = board.source.total;
    out.press_work = board.work;
    waterView();
    landView();
    for (int j = 0; j < KW2_RAFT; ++j) {
      const auto &p = board.pieces[j];
      out.cork[3 * j] = float(p.x);
      out.cork[3 * j + 1] = float(p.y);
      out.cork[3 * j + 2] = float(p.z);
    }
    for (int j = 0; j < KPU_FABRIC_PANEL; ++j) {
      for (int k = 0; k < 3; ++k) {
        out.cape[3 * j + k] = float(fabric.xyz[j][k]);
      }
    }
  }
};
static_assert(offsetof(Kw2View, x) == 32 && offsetof(Kw2View, water) == 160);
} // namespace shore
static thread_local const char *last_error = "";
extern "C" {
const char *kw2_error() { return last_error; }
void *kw2_create(int filled) {
  last_error = "";
  if (filled != 0 && filled != 1) {
    last_error = "filled must be zero or one";
    return nullptr;
  }
  try {
    return new shore::World(filled == 1);
  } catch (const char *reason) {
    last_error = reason;
  } catch (const std::bad_alloc &) {
    last_error = "world allocation failed";
  }
  return nullptr;
}
void kw2_destroy(void *w) { delete static_cast<shore::World *>(w); }
int kw2_control(void *w, double x, double z, int wind, int tug) {
  if (!w || !(x >= -1 && x <= 1 && z >= -1 && z <= 1) ||
      (wind != 0 && wind != 1) || (tug != 0 && tug != 1)) {
    return 0;
  }
  auto &m = *static_cast<shore::World *>(w);
  const double length = std::max(1., std::hypot(x, z));
  m.dx = x / length;
  m.dz = z / length;
  m.breeze = wind;
  m.tug = tug;
  return 1;
}
int kw2_step(void *w, double dt) {
  return w && dt == 1. / 60. && static_cast<shore::World *>(w)->advance();
}
const Kw2View *kw2_view(const void *w) {
  return w ? &static_cast<const shore::World *>(w)->out : nullptr;
}
const KpuFabricFrame *kw2_cloth(const void *w) {
  return w ? &static_cast<const shore::World *>(w)->fabric : nullptr;
}
uint32_t kw2_view_bytes() { return sizeof(Kw2View); }
double kw2_print_at(const void *w, double x, double z) {
  if (!w || !std::isfinite(x) || !std::isfinite(z) || std::abs(x) > 10000 ||
      std::abs(z) > 10000) {
    return -1;
  }
  return static_cast<const shore::World *>(w)->mud.at(x, z);
}
}
