// 【职责】把同一真实 BVH 的独立声学线段按片分给两工，用双帧池存放结果和访问计数。
// 【输入输出】普通受控三角网格和每线段两端，返回每条线段各遮挡体掩码。
// 【不变量】仅派发数据库无关的几何，运行前验证一次边界，线程不写同一结果槽。
// 【修改指南】曲线和材质仍归原声学模块所有；请勿复制一份临时假算法来跑基准。
#include "arena_api.h"

#include <algorithm>
#include <atomic>
#include <cstring>
#include <limits>
#include <memory>
#include <new>

#include "../../zenith/audio/p18_geometry.hpp"
#include "arena.hpp"
#include "lanes.hpp"
namespace {
using zenith::acoustic18::Mesh;
using zenith::acoustic18::V;
static_assert(sizeof(P18JobFacts) == 40, "P18JobFacts ABI layout must remain 40 bytes");
struct Runtime {
    virtual ~Runtime() = default;
    p18::jobs::Lanes* parallel{};
    bool lockfree = std::atomic<std::int64_t>{}.is_lock_free() &&
                    std::atomic<std::uint32_t>{}.is_lock_free();
    p18::jobs::FrameArena arena;
    Mesh mesh;
    std::uint64_t frame{};
    bool ready{};
    int last_error{P18_JOBS_OK};
};
// A dual-lane handle owns its queue inline; a single-lane handle never reserves it.
struct ParallelRuntime final : Runtime {
    p18::jobs::Lanes lanes{2};
    ParallelRuntime() {
        parallel = &lanes;
        lockfree = lanes.lockfree();
    }
};
bool mul_size(std::size_t count, std::size_t elem_size, std::size_t& out) noexcept {
    if (elem_size != 0 && count > (std::numeric_limits<std::size_t>::max)() / elem_size) {
        return false;
    }
    out = count * elem_size;
    return true;
}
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
        if (n == 2) {
            return static_cast<Runtime*>(new ParallelRuntime());
        }
        return new Runtime();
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
    r.last_error = r.ready ? P18_JOBS_OK : P18_JOBS_ERR_INVALID_ARG;
    return r.ready;
}
int p18_jobs_rays(void* h, const double* rays, unsigned n, unsigned grain, uint32_t* masks,
                  P18JobFacts* f) {
    if (!h) {
      return 0;
    }
    auto& r = *static_cast<Runtime*>(h);
    if (!masks || !f || f->bytes != sizeof(*f) || grain < 64 || grain > 256 ||
        !valid_rays(rays, n)) {
      r.last_error = P18_JOBS_ERR_INVALID_ARG;
      return 0;
    }
    if (!r.ready) {
      r.last_error = P18_JOBS_ERR_NOT_READY;
      return 0;
    }
    const unsigned jobs = (n - 1u) / grain + 1u;
    std::size_t masks_bytes = 0;
    std::size_t visits_bytes = 0;
    if (!mul_size(static_cast<std::size_t>(n), sizeof(*masks), masks_bytes) ||
        !mul_size(static_cast<std::size_t>(jobs), sizeof(unsigned), visits_bytes)) {
      r.last_error = P18_JOBS_ERR_OVERFLOW;
      return 0;
    }
    r.arena.begin(r.frame);
    auto* m = static_cast<uint32_t*>(r.arena.get(masks_bytes));
    auto* v = static_cast<unsigned*>(r.arena.get(visits_bytes));
    if (!m || !v) {
      r.last_error = P18_JOBS_ERR_ARENA_OOM;
      return 0;
    }
    Batch b{&r.mesh, rays, n, grain, m, v};
    p18::jobs::Counts c{};
    if (!r.parallel) {
        // A lone owner formerly popped these same slices in reverse. It needs no work queue.
        for (unsigned remaining = jobs; remaining != 0; --remaining) {
            slice(&b, remaining - 1);
        }
        c.owner = jobs;
    } else if (!r.parallel->run(jobs, slice, &b, false, c)) {
        r.last_error = P18_JOBS_ERR_LANE_FAILED;
        return 0;
    }
    std::uint64_t visits = 0;
    for (unsigned i = 0; i < jobs; i++) {
      visits += v[i];
    }
    std::memcpy(masks, m, masks_bytes);
    *f = {sizeof(*f), c.owner, c.stolen, r.lockfree, r.arena.water(), ++r.frame, visits};
    r.last_error = P18_JOBS_OK;
    return 1;
}
int p18_jobs_last_error(const void* h) {
    if (!h) {
      return P18_JOBS_ERR_INVALID_ARG;
    }
    return static_cast<const Runtime*>(h)->last_error;
}
}
