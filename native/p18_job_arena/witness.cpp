// 【职责】观察真实 10,000 次异线程窃取与 1,000 个声学帧，检查重号漏号和真实遮挡掩码。
// 【上下游】样本全为自有几何，独立解析矩形交点，不接真实用户输入。
// 【不变量】最多同时两工，串/并使用相同输入；记 CPU 实测时间，不外推实机。
// 【修改指南】单次通过不是证明“零数据竞争”；另有独立 TSan 自身运行结果。
#include <algorithm>
#include <array>
#include <atomic>
#include <chrono>
#include <cstdio>
#include <cstdlib>
#include <thread>

#include "address_api.h"
#include "arena.hpp"
#include "arena_api.h"
#include "lanes.hpp"
#ifndef P18_NO_METER
extern "C" void p18_alloc_watch(int);
extern "C" unsigned long long p18_alloc_events();
#else
static void p18_alloc_watch(int) {}
static unsigned long long p18_alloc_events() { return 0; }
#endif
using Clock = std::chrono::steady_clock;
namespace {
void require(bool yes, const char* why) {
    if (!yes) {
        std::fprintf(stderr, "%s\n", why);
        std::exit(2);
    }
}
struct Ticket {
    std::array<std::atomic_uint, 10000> seen{};
    std::thread::id owner;
    std::atomic_uint owner_hits{};
};
void tag(void* v, uint32_t id) noexcept {
    auto& x = *static_cast<Ticket*>(v);
    x.seen[id].fetch_add(1, std::memory_order_relaxed);
    if (std::this_thread::get_id() == x.owner) {
      x.owner_hits.fetch_add(1, std::memory_order_relaxed);
    }
}
p18::jobs::Counts tickets(p18::jobs::Lanes& pool, bool background) {
    Ticket t{};
    t.owner = std::this_thread::get_id();
    p18::jobs::Counts c;
    require(pool.run(10000, tag, &t, background, c), "ticket batch did not complete");
    for (const auto& n : t.seen) {
      require(n.load() == 1, "duplicate or lost work");
    }
    require(t.owner_hits.load() == c.owner, "wrong lane ownership");
    if (background) {
      require(c.stolen == 10000, "handoff did not run in other thread");
    }
    return c;
}
constexpr unsigned rays = 2048;
using RayList = std::array<double, rays * 6>;
using Masks = std::array<uint32_t, rays>;
void fill(RayList& r, Masks& oracle) {
    for (unsigned i = 0; i < rays; i++) {
        double y = -3.941 + (i % 64) * .127, z = -1.73 + (i / 64) * .37;
        std::array<double, 6> v{-3, y, z, 3, y, z};
        std::copy(v.begin(), v.end(), r.begin() + 6 * i);
        oracle[i] = (y > -2 && y < 2 && z > 0 && z < 8);
    }
}
struct FrameStats {
    uint64_t owner{}, stolen{}, visits{}, water{}, heap{};
    unsigned hits{};
    double ms{};
};
FrameStats frame_study(unsigned lanes) {
    RayList r;
    Masks expected{}, out{};
    fill(r, expected);
    void* h = p18_jobs_create(lanes);
    require(h, "create acoustic lanes");
    const double xyz[] = {0, -2, 0, 0, 2, 0, 0, 2, 8, 0, -2, 8};
    const uint32_t faces[] = {0, 1, 2, 0, 0, 0, 2, 3, 0, 0};
    require(p18_jobs_scene(h, xyz, 4, faces, 2), "owned stone wall");
    P18JobFacts f{sizeof(P18JobFacts), 0, 0, 0, 0, 0, 0};
    FrameStats t{};
    require(p18_jobs_rays(h, r.data(), rays, 64, out.data(), &f), "warm frame");
    auto start = Clock::now();
    p18_alloc_watch(1);
    for (unsigned i = 0; i < 1000; i++) {
        require(p18_jobs_rays(h, r.data(), rays, 64, out.data(), &f), "acoustic frame failed");
        require(out == expected, "analytic rectangle and live BVH disagree");
        require(f.owner + f.stolen == rays / 64, "wrong number of slices");
        require(lanes != 1 || f.stolen == 0, "single owner reported stolen work");
        require(f.frame == i + 2, "wrong frame sequence after warmup");
        t.owner += f.owner;
        t.stolen += f.stolen;
        t.visits += f.ray_visits;
    }
    p18_alloc_watch(0);
    t.ms = std::chrono::duration<double, std::milli>(Clock::now() - start).count();
    t.heap = p18_alloc_events();
    t.water = f.arena_water;
    t.hits = std::count(out.begin(), out.end(), 1u);
    p18_jobs_destroy(h);
    return t;
}
struct Cost {
    double p50, p99;
    std::uint64_t checksum, high;
};
Cost arena_cost() {
    p18::jobs::FrameArena a;
    std::array<double, 1000> v{};
    std::uint64_t sum = 0;
    for (unsigned f = 0; f < v.size(); f++) {
        a.begin(f);
        auto start = Clock::now();
        for (unsigned i = 0; i < 512; i++) {
            void* p = a.get(8 + i % 31);
            require(p && ((uintptr_t(p) & 63u) == 0), "alignment");
            sum += uintptr_t(p) & 65535u;
            std::atomic_signal_fence(std::memory_order_seq_cst);
        }
        v[f] = std::chrono::duration<double, std::nano>(Clock::now() - start).count() / 512;
    }
    a.begin(1000);
    require(a.get(128 * 1024) && !a.get(1), "arena capacity");
    std::sort(v.begin(), v.end());
    return {v[499], v[989], sum, a.water()};
}
#ifndef P18_NO_METER
void verify_allocation_meter() {
    // Positive control in the very same linked executable, outside the frame interval.
    p18_alloc_watch(1);
    void* volatile control = ::operator new(37);
    ::operator delete(control);
    p18_alloc_watch(0);
    const auto ordinary_control = p18_alloc_events();
    require(ordinary_control >= 2, "ordinary allocation control");
    p18_alloc_watch(1);
    void* volatile aligned = ::operator new(37, std::align_val_t{64});
    require(reinterpret_cast<uintptr_t>(aligned) % 64 == 0, "aligned positive control");
    ::operator delete(aligned, std::align_val_t{64});
    p18_alloc_watch(0);
    const auto aligned_control = p18_alloc_events();
    require(aligned_control >= 2, "aligned allocation control");
    // Call the actual linked C imports, not the counting wrappers themselves.
    auto* volatile alloc = &std::malloc;
    auto* volatile zero = &std::calloc;
    auto* volatile resize = &std::realloc;
    auto* volatile release = &std::free;
    p18_alloc_watch(1);
    void* sample = alloc(32);
    require(sample != nullptr, "malloc positive control");
    sample = resize(sample, 64);
    require(sample != nullptr, "realloc positive control");
    release(sample);
    sample = zero(2, 16);
    require(sample != nullptr, "calloc positive control");
    release(sample);
    p18_alloc_watch(0);
    const auto c_control = p18_alloc_events();
    require(c_control >= 5, "linked C heap controls");
    std::fprintf(stderr, "allocator_controls ordinary=%llu aligned=%llu c_runtime=%llu pointer_bytes=%zu\n",
                 ordinary_control, aligned_control, c_control, sizeof(void*));
}
#endif

const char* measured_heap(uint64_t events, char (&buffer)[32]) {
#ifdef P18_NO_METER
    (void)events;
    (void)buffer;
    return "null"; // Diagnostic builds have no measured count, not zero.
#else
    std::snprintf(buffer, sizeof(buffer), "%llu", (unsigned long long)events);
    return buffer;
#endif
}
}  // namespace

int main() {
#ifndef P18_NO_METER
    verify_allocation_meter();
#endif
    p18::jobs::Counts dedicated{}, mixed{};
    bool lockfree;
    {
        p18::jobs::Lanes q(2);
        lockfree = q.lockfree();
        dedicated = tickets(q, true);
        mixed = tickets(q, false);
    }
    auto frames = frame_study(2);
    const auto serial = frame_study(1);
    require(serial.visits == frames.visits && serial.hits == frames.hits &&
            serial.water == frames.water && !serial.heap, "serial and parallel frames disagree");
    auto a = arena_cost();
    P18Address addr{};
    addr.bytes = sizeof(addr);
    P18Topology topo{};
    topo.bytes = sizeof(topo);
    require(p18_jobs_address(&addr) && p18_jobs_topology(&topo), "self observation");
    char heap_json[32];
    char serial_heap_json[32];
    std::printf(
        "{\"dedicated_cross_thread_steals\":%u,\"mixed_owner\":%u,\"mixed_steals\":%u,"
        "\"serial_owner_tasks\":%llu,\"serial_heap_calls\":%s,\"serial_elapsed_ms\":%.6f,"
        "\"native_indices_lockfree\":%d,\"frames\":1000,\"rays_each\":%u,\"blocked_each\":%u,"
        "\"frame_owner_tasks\":%llu,\"frame_stolen_tasks\":%llu,\"triangle_visits\":%llu,"
        "\"frame_arena_high\":%llu,\"visible_heap_calls\":%s,\"elapsed_ms\":%.6f,"
        "\"arena_512_alloc_batch_p50_ns_each\":%.5f,\"arena_512_alloc_batch_p99_ns_each\":%.5f,"
        "\"arena_max\":%llu,\"checksum\":%llu,\"self_rss\":%llu,\"pointer_bits\":%u,\"free_known\":%u,"
        "\"largest_free_bytes\":%llu,\"executable_laa\":%u,\"logical_affinity\":%u,\"max_lanes\":%"
        "u}\n",
        dedicated.stolen, mixed.owner, mixed.stolen, (unsigned long long)serial.owner,
        measured_heap(serial.heap, serial_heap_json), serial.ms, int(lockfree), rays, frames.hits,
        (unsigned long long)frames.owner, (unsigned long long)frames.stolen,
        (unsigned long long)frames.visits, (unsigned long long)frames.water,
        measured_heap(frames.heap, heap_json), frames.ms, a.p50, a.p99, (unsigned long long)a.high,
        (unsigned long long)a.checksum, (unsigned long long)addr.working_set, addr.pointer_bits,
        addr.free_known, (unsigned long long)addr.largest_free, addr.executable_laa, topo.logical,
        topo.quota_lanes);
    return frames.heap ? 3 : 0;
}
