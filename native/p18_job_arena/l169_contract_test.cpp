// 【职责】验证 malloc_witness 的 C++17 对齐/nothrow 契约与 Lanes 构造约束及入队失败回滚。
// 【上下游】链接 malloc_witness.cpp 与 --wrap 堆拦截；不依赖外部资产或游戏进程。
// 【不变量】每次断言均在本地线程或受控双工内完成，不泄露脏任务也不吞异常。
// 【修改指南】运行 `make OUT=/tmp/p18_test contract-test` 验证全量回归。
#include <array>
#include <atomic>
#include <cstddef>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <limits>
#include <mutex>
#include <new>
#include <stdexcept>
#include <vector>

#include "arena_api.h"
#include "lanes.hpp"

#ifndef P18_NO_METER
extern "C" void p18_alloc_watch(int);
extern "C" unsigned long long p18_alloc_events();
#else
static void p18_alloc_watch(int) {}
static unsigned long long p18_alloc_events() { return 2; }
#endif

namespace {
void require(bool ok, const char* msg) {
    if (!ok) {
        std::fprintf(stderr, "[FAIL] %s\n", msg);
        std::exit(2);
    }
}

void test_aligned_and_nothrow_alloc() {
    constexpr std::array<std::size_t, 6> aligns{1, 2, 4, 8, 16, 64};
    for (std::size_t a : aligns) {
        const auto av = static_cast<std::align_val_t>(a);
        p18_alloc_watch(1);
        void* p1 = ::operator new(16, av);
        require(p1 != nullptr, "aligned operator new returned null");
        require((reinterpret_cast<std::uintptr_t>(p1) % a) == 0, "aligned operator new alignment");
        ::operator delete(p1, av);
        p18_alloc_watch(0);
        require(p18_alloc_events() >= 2, "aligned operator new not metered");

        p18_alloc_watch(1);
        void* p2 = ::operator new[](16, av);
        require(p2 != nullptr, "aligned operator new[] returned null");
        require((reinterpret_cast<std::uintptr_t>(p2) % a) == 0, "aligned operator new[] alignment");
        ::operator delete[](p2, av);
        p18_alloc_watch(0);
        require(p18_alloc_events() >= 2, "aligned operator new[] not metered");

        p18_alloc_watch(1);
        void* p3 = ::operator new(16, av, std::nothrow);
        require(p3 != nullptr, "aligned nothrow operator new returned null");
        require((reinterpret_cast<std::uintptr_t>(p3) % a) == 0, "aligned nothrow alignment");
        ::operator delete(p3, av, std::nothrow);
        p18_alloc_watch(0);
        require(p18_alloc_events() >= 2, "aligned nothrow operator new not metered");

        p18_alloc_watch(1);
        void* p4 = ::operator new[](16, av, std::nothrow);
        require(p4 != nullptr, "aligned nothrow operator new[] returned null");
        require((reinterpret_cast<std::uintptr_t>(p4) % a) == 0, "aligned nothrow[] alignment");
        ::operator delete[](p4, av, std::nothrow);
        p18_alloc_watch(0);
        require(p18_alloc_events() >= 2, "aligned nothrow operator new[] not metered");
    }
}

void test_unaligned_nothrow_and_invalid_alloc() {
    p18_alloc_watch(1);
    void* p1 = ::operator new(24, std::nothrow);
    require(p1 != nullptr, "nothrow operator new failed");
    ::operator delete(p1, std::nothrow);
    p18_alloc_watch(0);
    require(p18_alloc_events() >= 2, "nothrow operator new not metered");

    p18_alloc_watch(1);
    void* p2 = ::operator new[](24, std::nothrow);
    require(p2 != nullptr, "nothrow operator new[] failed");
    ::operator delete[](p2, std::nothrow);
    p18_alloc_watch(0);
    require(p18_alloc_events() >= 2, "nothrow operator new[] not metered");

#ifndef P18_NO_METER
    constexpr std::array<std::size_t, 4> bad_aligns{0, 3, 6, 12};
    for (std::size_t a : bad_aligns) {
        const auto av = static_cast<std::align_val_t>(a);
        bool threw = false;
        p18_alloc_watch(1);
        try {
            void* p = ::operator new(16, av);
            ::operator delete(p, av);
        } catch (const std::bad_alloc&) {
            threw = true;
        }
        p18_alloc_watch(0);
        require(threw, "non-power-of-two aligned new did not throw bad_alloc");
        require(p18_alloc_events() >= 1, "invalid aligned new not metered");

        p18_alloc_watch(1);
        void* p_nt = ::operator new(16, av, std::nothrow);
        p18_alloc_watch(0);
        require(p_nt == nullptr, "non-power-of-two nothrow aligned new did not return null");
        require(p18_alloc_events() >= 1, "invalid nothrow aligned new not metered");
    }

    volatile std::size_t huge = std::numeric_limits<std::size_t>::max();
    p18_alloc_watch(1);
    void* p_huge = ::operator new(huge, std::nothrow);
    p18_alloc_watch(0);
    require(p_huge == nullptr, "huge nothrow new did not return null");
    require(p18_alloc_events() >= 1, "huge nothrow new not metered");
#endif
}

struct BatchRecord {
    std::array<std::atomic_uint, 64> seen{};
    std::atomic_uint total{};
};

void record_work(void* opaque, std::uint32_t id) noexcept {
    auto& r = *static_cast<BatchRecord*>(opaque);
    if (id < r.seen.size()) {
        r.seen[id].fetch_add(1, std::memory_order_relaxed);
    }
    r.total.fetch_add(1, std::memory_order_relaxed);
}

void test_lanes_constructor_contract() {
    constexpr std::array<unsigned, 4> invalid_counts{0, 3, 4, 16};
    for (unsigned count : invalid_counts) {
        bool threw = false;
        try {
            p18::jobs::Lanes invalid_pool(count);
            (void)invalid_pool;
        } catch (const std::invalid_argument&) {
            threw = true;
        }
        require(threw, "Lanes(invalid) silently succeeded instead of throwing");
        require(p18_jobs_create(count) == nullptr, "p18_jobs_create(invalid) did not return null");
    }

    p18::jobs::Lanes single(1);
    BatchRecord single_rec{};
    p18::jobs::Counts single_counts{};
    require(!single.run(8, record_work, &single_rec, true, single_counts),
            "Lanes(1) must reject background_only");
    require(single.run(8, record_work, &single_rec, false, single_counts),
            "Lanes(1) single-lane run failed");
    require(single_counts.owner == 8 && single_counts.stolen == 0, "Lanes(1) counts mismatch");

    p18::jobs::Lanes dual(2);
    BatchRecord dual_rec{};
    p18::jobs::Counts dual_counts{};
    require(dual.run(16, record_work, &dual_rec, true, dual_counts),
            "Lanes(2) background_only run failed");
    require(dual_counts.owner == 0 && dual_counts.stolen == 16, "Lanes(2) background counts");
}

struct RollbackProbe {
    static std::atomic_uint remaining;
    static std::atomic_uint rollback_pops;
};
std::atomic_uint RollbackProbe::remaining{0};
std::atomic_uint RollbackProbe::rollback_pops{0};

class BoundedDeque {
    static constexpr std::size_t limit = 8;
    std::mutex mu;
    std::vector<std::uint32_t> items;

   public:
    bool push(std::uint32_t id) noexcept {
        std::lock_guard g(mu);
        if (items.size() >= limit) {
            return false;
        }
        items.push_back(id);
        RollbackProbe::remaining.store(static_cast<unsigned>(items.size()),
                                       std::memory_order_relaxed);
        return true;
    }
    bool pop(std::uint32_t& id) noexcept {
        std::lock_guard g(mu);
        if (items.empty()) {
            return false;
        }
        id = items.back();
        items.pop_back();
        RollbackProbe::remaining.store(static_cast<unsigned>(items.size()),
                                       std::memory_order_relaxed);
        RollbackProbe::rollback_pops.fetch_add(1, std::memory_order_relaxed);
        return true;
    }
    p18::jobs::StealStatus steal_status(std::uint32_t& id) noexcept {
        std::lock_guard g(mu);
        if (items.empty()) {
            return p18::jobs::StealStatus::empty;
        }
        id = items.front();
        items.erase(items.begin());
        RollbackProbe::remaining.store(static_cast<unsigned>(items.size()),
                                       std::memory_order_relaxed);
        return p18::jobs::StealStatus::ok;
    }
    bool lockfree() const noexcept { return false; }
};

void verify_push_rollback_for(unsigned lane_count) {
    RollbackProbe::remaining.store(0);
    RollbackProbe::rollback_pops.store(0);
    p18::jobs::BasicLanes<BoundedDeque> pool(lane_count);
    BatchRecord failed_rec{};
    p18::jobs::Counts counts{};
    require(!pool.run(12, record_work, &failed_rec, false, counts),
            "push overflow should return false");
    require(failed_rec.total.load() == 0, "failed run must not execute callbacks");
    require(RollbackProbe::remaining.load() == 0, "failed run left dirty items in deque");
    require(RollbackProbe::rollback_pops.load() == 8, "rollback did not pop all pushed items");

    BatchRecord clean_rec{};
    require(pool.run(6, record_work, &clean_rec, false, counts),
            "subsequent run after push rollback failed");
    require(counts.owner + counts.stolen == 6, "subsequent run count mismatch");
    require(clean_rec.total.load() == 6, "subsequent run executed unexpected extra tasks");
    for (std::uint32_t i = 0; i < 6; ++i) {
        require(clean_rec.seen[i].load() == 1, "subsequent run missing or duplicate task id");
    }
}
}  // namespace

int main() {
    test_aligned_and_nothrow_alloc();
    test_unaligned_nothrow_and_invalid_alloc();
    test_lanes_constructor_contract();
    verify_push_rollback_for(1);
    verify_push_rollback_for(2);
    std::printf("[PASS] l169_contract_test\n");
    return 0;
}
