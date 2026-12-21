// 【职责】把同一真实 BVH 的独立声学线段按片分给两工，用双帧池存放结果和访问计数。
// 【输入输出】普通受控三角网格和每线段两端，返回每条线段各遮挡体掩码。
// 【不变量】仅派发数据库无关的几何，运行前验证一次边界，线程不写同一结果槽。
// 【修改指南】曲线和材质仍归原声学模块所有；请勿复制一份临时假算法来跑基准。
#include "arena_api.h"

#include <algorithm>
#include <cstring>
#include <new>

#include "../../zenith/audio/p18_geometry.hpp"
#include "arena.hpp"
#include "lanes.hpp"
namespace {
using zenith::acoustic18::Mesh;
using zenith::acoustic18::V;
struct Runtime {
    explicit Runtime(unsigned n) : lanes(n) {}
    p18::jobs::Lanes lanes;
    p18::jobs::FrameArena arena;
    Mesh mesh;
    std::uint64_t frame{};
    bool ready{};
};
struct Batch {
    const Mesh* mesh;
    const double* rays;
    unsigned count, grain;
    std::uint32_t* masks;
    unsigned* visits;
};
void slice(void* opaque, std::uint32_t part) noexcept {
    auto& b = *static_cast<Batch*>(opaque);
    unsigned seen = 0;
    for (unsigned i = part * b.grain; i < std::min(b.count, (part + 1) * b.grain); ++i) {
        const double* a = b.rays + i * 6;
        b.masks[i] = b.mesh->mask({a[0], a[1], a[2]}, {a[3], a[4], a[5]}, seen);
    }
    b.visits[part] = seen;
}
bool valid_rays(const double* v, unsigned count) {
    if (!v || !count || count > 24576) {
      return false;
    }
    for (unsigned i = 0; i < 2 * count; ++i) {
        if (!zenith::acoustic18::valid({v[3 * i], v[3 * i + 1], v[3 * i + 2]})) {
          return false;
        }
    }
    return true;
}
}  // namespace
extern "C" {
void* p18_jobs_create(unsigned n) {
    if (n != 1 && n != 2) {
      return nullptr;
    }
    try {
        return new Runtime(n);
    } catch (const std::exception&) {
        return nullptr;
    }
}
void p18_jobs_destroy(void* h) { delete static_cast<Runtime*>(h); }
int p18_jobs_scene(void* h, const double* xyz, unsigned nv, const uint32_t* faces, unsigned nt) {
    if (!h) {
      return 0;
    }
    auto& r = *static_cast<Runtime*>(h);
    r.ready = r.mesh.build(xyz, nv, faces, nt);
    return r.ready;
}
int p18_jobs_rays(void* h, const double* rays, unsigned n, unsigned grain, uint32_t* masks,
                  P18JobFacts* f) {
    if (!h || !masks || !f || f->bytes != sizeof(*f) || grain < 64 || grain > 256 ||
        !valid_rays(rays, n)) {
      return 0;
    }
    auto& r = *static_cast<Runtime*>(h);
    if (!r.ready) {
      return 0;
    }
    const unsigned jobs = (n + grain - 1) / grain;
    r.arena.begin(r.frame);
    auto* m = static_cast<uint32_t*>(r.arena.get(n * sizeof(*masks)));
    auto* v = static_cast<unsigned*>(r.arena.get(jobs * sizeof(unsigned)));
    if (!m || !v) {
      return 0;
    }
    Batch b{&r.mesh, rays, n, grain, m, v};
    p18::jobs::Counts c{};
    if (!r.lanes.run(jobs, slice, &b, false, c)) {
      return 0;
    }
    std::uint64_t visits = 0;
    for (unsigned i = 0; i < jobs; i++) {
      visits += v[i];
    }
    std::memcpy(masks, m, n * sizeof(*masks));
    *f = {sizeof(*f), c.owner, c.stolen, r.lanes.lockfree(), r.arena.water(), ++r.frame, visits};
    return 1;
}
}
