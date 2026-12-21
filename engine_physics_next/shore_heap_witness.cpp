// 仅 Linux 自有进程性能见证。实际 libc 分配入口计数有正对照，无外部进程或资源。
#include "shore_ground.hpp"
#include "zenith_world_v2.h"
#include <algorithm>
#include <array>
#include <chrono>
#include <cmath>
#include <cstdio>
#include <cstdlib>
#include <cstring>
extern "C" void *__libc_malloc(size_t);
extern "C" void *__libc_calloc(size_t, size_t);
extern "C" void *__libc_realloc(void *, size_t);
extern "C" void *__libc_memalign(size_t, size_t);
static thread_local bool armed = false;
static thread_local unsigned allocations = 0;
extern "C" void *malloc(size_t n) {
  if (armed) {
    ++allocations;
  }
  return __libc_malloc(n);
}
extern "C" void *calloc(size_t n, size_t s) {
  if (armed) {
    ++allocations;
  }
  return __libc_calloc(n, s);
}
extern "C" void *realloc(void *p, size_t n) {
  if (armed) {
    ++allocations;
  }
  return __libc_realloc(p, n);
}
extern "C" void *aligned_alloc(size_t a, size_t n) {
  if (armed) {
    ++allocations;
  }
  return __libc_memalign(a, n);
}
static volatile unsigned char *observe;
static bool ring() {
  shore::Marks m;
  m.center(4, 3);
  m.stamp(4.1, 3, .05);
  const double a = m.at(4.1, 3);
  m.center(4.35, 3.14);
  const double b = m.at(4.1, 3);
  m.center(18, 3);
  m.center(4, 3);
  return a > .04 && a == b && m.at(4.1, 3) == 0;
}
int main() {
  armed = true;
  observe = static_cast<unsigned char *>(malloc(47));
  observe[0] = 7;
  armed = false;
  auto pos = allocations;
  allocations = 0;
  free(const_cast<unsigned char *>(observe));
  auto *w = kw2_create(1), *idle = kw2_create(1), *dry = kw2_create(0);
  if (!w || !idle || !dry) {
    std::fprintf(stderr, "cannot create authored world: %s\n", kw2_error());
    return 1;
  }
  const auto before = *kw2_view(w);
  bool valid = !kw2_step(w, .01) && !kw2_control(w, 4, 0, 0, 0) &&
               kw2_view(w)->tick == 0;
  kw2_control(w, .9, 0, 1, 1);
  kw2_control(dry, .9, 0, 1, 1);
  std::array<long long, 72> ns{};
  double maxwave = 0, maxwet = 0, maxreed = 0, maxprint = 0, firstSection = 0;
  for (unsigned k = 0; k < ns.size(); ++k) {
    const auto a = std::chrono::steady_clock::now();
    armed = true;
    const int ok = kw2_step(w, 1. / 60.);
    armed = false;
    const auto b = std::chrono::steady_clock::now();
    ns[k] = std::chrono::duration_cast<std::chrono::nanoseconds>(b - a).count();
    if (!ok || !kw2_step(idle, 1. / 60.) || !kw2_step(dry, 1. / 60.)) {
      std::fprintf(stderr, "frame %u fault=%u\n", k, kw2_view(w)->fault);
      return 2;
    }
    const auto *x = kw2_view(w);
    maxwave = std::max(maxwave, x->wave);
    maxwet = std::max(maxwet, x->wet);
    maxreed = std::max(maxreed, x->reed_peak);
    maxprint = std::max(maxprint, x->print_peak);
    if (!firstSection && x->broken) {
      firstSection = k + 1;
    }
  }
  auto *v = kw2_view(w), *q = kw2_view(idle), *d = kw2_view(dry);
  std::sort(ns.begin(), ns.end());
  std::printf("{\"frames\":%u,\"microsteps\":%u,\"libc_controls\":%u,\"active_"
              "frame_allocations\":%u,"
              "\"native_p50_ns\":%lld,\"native_p95_ns\":%lld,\"mass_start\":%."
              "17g,\"mass_end\":%.17g,"
              "\"wave\":%.17g,\"quiet_wave\":%.17g,\"wet\":%.17g,\"dry_wet\":%."
              "17g,\"reaction\":%.17g,"
              "\"wet_x\":%.17g,\"dry_x\":%.17g,\"reed\":%.17g,\"footprint\":%."
              "17g,\"marks\":%u,"
              "\"first_unclip\":%.0f,\"broken\":%u,\"quiet_broken\":%u,"
              "\"bonds\":%u,\"groups\":%u,"
              "\"voronoi_volume\":%.17g,\"ring_scroll_clear\":%s,\"bad_input_"
              "refused\":%s,\"frame_bytes\":%u}\n",
              v->tick, v->microsteps, pos, allocations, ns[36], ns[68],
              before.water_mass, v->water_mass, maxwave, q->wave, maxwet,
              d->wet, v->reaction, v->x, d->x, maxreed, maxprint, v->marks,
              firstSection, v->broken, q->broken, v->bonds, v->groups,
              v->raft_volume, ring() ? "true" : "false",
              valid ? "true" : "false", kw2_view_bytes());
  kw2_destroy(w);
  kw2_destroy(idle);
  kw2_destroy(dry);
  return 0;
}
