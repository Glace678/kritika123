// 【职责】验证 Chase–Lev 队列 16 线程并发窃取、1 拥有者+15 窃取者混合竞争及满队列边界。
// 【上下游】直接测试 p18::jobs::Deque 三态窃取接口与变量级 seq_cst 内存序，不依赖外部资产。
// 【不变量】每轮无丢任务、无重复执行、无非空提前退出，并在 TSan/ASan/UBSan 下零报错。
// 【修改指南】保持单函数不超过 50 行、三层嵌套上限；新增回归用例统一在 main 中汇总输出 JSON。
#include <atomic>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <thread>
#include <vector>

#include "deque.hpp"

namespace {

using p18::jobs::Deque;
using p18::jobs::StealStatus;

constexpr std::uint32_t kTasksPerRound = 16000;
constexpr std::uint32_t kRounds = 10;
constexpr std::uint32_t kThreads = 16;
constexpr std::uint32_t kCapacity = 16384;

void require(bool cond, const char* msg) {
    if (!cond) {
        std::fprintf(stderr, "l169_stress_test failure: %s\n", msg);
        std::exit(2);
    }
}

struct RoundResult {
    std::uint64_t lost{};
    std::uint64_t dup{};
    std::uint64_t aborts{};
    std::uint64_t premature_exits_while_nonempty{};
    std::uint64_t owner_popped{};
    std::uint64_t stolen{};
};

void accumulate_seen(const std::vector<std::atomic<std::uint32_t>>& seen, RoundResult& out) {
    for (const auto& slot : seen) {
        const auto count = slot.load(std::memory_order_relaxed);
        if (count == 0) {
            ++out.lost;
        } else if (count > 1) {
            out.dup += (count - 1);
        }
    }
}

void thief_drain_round(Deque& deque, std::vector<std::atomic<std::uint32_t>>& seen,
                       std::atomic<std::uint32_t>& ready, std::atomic<bool>& go,
                       std::atomic<std::uint64_t>& aborts,
                       std::atomic<std::uint64_t>& premature,
                       std::atomic<std::uint64_t>& stolen_total) {
    ready.fetch_add(1, std::memory_order_release);
    while (!go.load(std::memory_order_acquire)) {
        std::this_thread::yield();
    }
    std::uint64_t local_aborts = 0;
    std::uint64_t local_stolen = 0;
    std::uint32_t id = 0;
    for (;;) {
        const auto st = deque.steal_status(id);
        if (st == StealStatus::ok) {
            seen[id].fetch_add(1, std::memory_order_relaxed);
            ++local_stolen;
        } else if (st == StealStatus::abort) {
            ++local_aborts;
            std::this_thread::yield();
        } else {
            break;
        }
    }
    if (deque.steal_status(id) == StealStatus::ok) {
        seen[id].fetch_add(1, std::memory_order_relaxed);
        premature.fetch_add(1, std::memory_order_relaxed);
    }
    aborts.fetch_add(local_aborts, std::memory_order_relaxed);
    stolen_total.fetch_add(local_stolen, std::memory_order_relaxed);
}

RoundResult run_16_stealers_suite() {
    RoundResult total{};
    Deque deque;
    for (std::uint32_t r = 0; r < kRounds; ++r) {
        for (std::uint32_t i = 0; i < kTasksPerRound; ++i) {
            require(deque.push(i), "push failed in 16-stealer round");
        }
        std::vector<std::atomic<std::uint32_t>> seen(kTasksPerRound);
        std::atomic<std::uint32_t> ready{0};
        std::atomic<bool> go{false};
        std::atomic<std::uint64_t> aborts{0}, premature{0}, stolen{0};
        std::vector<std::thread> workers;
        workers.reserve(kThreads);
        for (std::uint32_t t = 0; t < kThreads; ++t) {
            workers.emplace_back(thief_drain_round, std::ref(deque), std::ref(seen),
                                 std::ref(ready), std::ref(go), std::ref(aborts),
                                 std::ref(premature), std::ref(stolen));
        }
        while (ready.load(std::memory_order_acquire) < kThreads) {
            std::this_thread::yield();
        }
        go.store(true, std::memory_order_release);
        for (auto& w : workers) {
            w.join();
        }
        accumulate_seen(seen, total);
        total.aborts += aborts.load(std::memory_order_relaxed);
        total.premature_exits_while_nonempty += premature.load(std::memory_order_relaxed);
        total.stolen += stolen.load(std::memory_order_relaxed);
    }
    return total;
}

void mixed_thief_worker(Deque& deque, std::vector<std::atomic<std::uint32_t>>& seen,
                        std::atomic<bool>& go, std::atomic<bool>& producer_done,
                        std::atomic<std::uint64_t>& aborts,
                        std::atomic<std::uint64_t>& premature,
                        std::atomic<std::uint64_t>& stolen_total) {
    while (!go.load(std::memory_order_acquire)) {
        std::this_thread::yield();
    }
    std::uint64_t local_aborts = 0;
    std::uint64_t local_stolen = 0;
    std::uint32_t id = 0;
    for (;;) {
        const auto st = deque.steal_status(id);
        if (st == StealStatus::ok) {
            seen[id].fetch_add(1, std::memory_order_relaxed);
            ++local_stolen;
        } else if (st == StealStatus::abort) {
            ++local_aborts;
            std::this_thread::yield();
        } else if (producer_done.load(std::memory_order_acquire)) {
            break;
        } else {
            std::this_thread::yield();
        }
    }
    if (deque.steal_status(id) == StealStatus::ok) {
        seen[id].fetch_add(1, std::memory_order_relaxed);
        premature.fetch_add(1, std::memory_order_relaxed);
    }
    aborts.fetch_add(local_aborts, std::memory_order_relaxed);
    stolen_total.fetch_add(local_stolen, std::memory_order_relaxed);
}

std::uint64_t owner_produce_and_pop(Deque& deque,
                                    std::vector<std::atomic<std::uint32_t>>& seen,
                                    std::atomic<bool>& producer_done) {
    std::uint64_t popped = 0;
    std::uint32_t id = 0;
    for (std::uint32_t i = 0; i < kTasksPerRound; ++i) {
        while (!deque.push(i)) {
            if (deque.pop(id)) {
                seen[id].fetch_add(1, std::memory_order_relaxed);
                ++popped;
            }
        }
        if ((i & 3u) == 3u && deque.pop(id)) {
            seen[id].fetch_add(1, std::memory_order_relaxed);
            ++popped;
        }
    }
    producer_done.store(true, std::memory_order_release);
    while (deque.pop(id)) {
        seen[id].fetch_add(1, std::memory_order_relaxed);
        ++popped;
    }
    return popped;
}

RoundResult run_mixed_owner_15_stealers_suite() {
    RoundResult total{};
    Deque deque;
    for (std::uint32_t r = 0; r < kRounds; ++r) {
        std::vector<std::atomic<std::uint32_t>> seen(kTasksPerRound);
        std::atomic<bool> go{false}, producer_done{false};
        std::atomic<std::uint64_t> aborts{0}, premature{0}, stolen{0};
        std::vector<std::thread> thieves;
        thieves.reserve(kThreads - 1);
        for (std::uint32_t t = 0; t < kThreads - 1; ++t) {
            thieves.emplace_back(mixed_thief_worker, std::ref(deque), std::ref(seen),
                                 std::ref(go), std::ref(producer_done), std::ref(aborts),
                                 std::ref(premature), std::ref(stolen));
        }
        go.store(true, std::memory_order_release);
        total.owner_popped += owner_produce_and_pop(deque, seen, producer_done);
        for (auto& w : thieves) {
            w.join();
        }
        accumulate_seen(seen, total);
        total.aborts += aborts.load(std::memory_order_relaxed);
        total.premature_exits_while_nonempty += premature.load(std::memory_order_relaxed);
        total.stolen += stolen.load(std::memory_order_relaxed);
    }
    return total;
}

void run_full_queue_boundary_regression() {
    Deque deque;
    require(deque.lockfree(), "deque atomics must be lock-free");
    for (std::uint32_t i = 0; i < kCapacity; ++i) {
        require(deque.push(i), "push failed before reaching capacity");
    }
    require(!deque.push(kCapacity), "push must fail when queue is full");

    std::uint32_t id = 0;
    require(deque.steal_status(id) == StealStatus::ok && id == 0,
            "steal_status must return oldest item 0");
    require(deque.push(kCapacity), "push must succeed after freeing one slot");
    require(!deque.push(kCapacity + 1), "push must fail again at capacity");

    require(deque.pop(id) && id == kCapacity, "pop must return newest item");
    std::uint32_t stolen_count = 0;
    while (deque.steal(id)) {
        ++stolen_count;
    }
    require(stolen_count == kCapacity - 1, "steal wrapper must drain remaining items");
    require(deque.steal_status(id) == StealStatus::empty, "drained deque must be empty");
    require(!deque.pop(id), "pop on empty deque must return false");
}

}  // namespace

int main() {
    run_full_queue_boundary_regression();
    const auto steal16 = run_16_stealers_suite();
    const auto mixed = run_mixed_owner_15_stealers_suite();

    std::printf(
        "{\"steal16\":{\"rounds\":%u,\"threads\":%u,\"tasks_per_round\":%u,"
        "\"stolen\":%llu,\"aborts\":%llu,\"lost\":%llu,\"dup\":%llu,"
        "\"premature_exits_while_nonempty\":%llu},"
        "\"mixed_1owner_15stealers\":{\"rounds\":%u,\"tasks_per_round\":%u,"
        "\"owner_popped\":%llu,\"stolen\":%llu,\"aborts\":%llu,\"lost\":%llu,"
        "\"dup\":%llu,\"premature_exits_while_nonempty\":%llu},"
        "\"boundary_regression\":\"pass\"}\n",
        kRounds, kThreads, kTasksPerRound, (unsigned long long)steal16.stolen,
        (unsigned long long)steal16.aborts, (unsigned long long)steal16.lost,
        (unsigned long long)steal16.dup,
        (unsigned long long)steal16.premature_exits_while_nonempty, kRounds, kTasksPerRound,
        (unsigned long long)mixed.owner_popped, (unsigned long long)mixed.stolen,
        (unsigned long long)mixed.aborts, (unsigned long long)mixed.lost,
        (unsigned long long)mixed.dup,
        (unsigned long long)mixed.premature_exits_while_nonempty);

    const bool ok = steal16.lost == 0 && steal16.dup == 0 &&
                    steal16.premature_exits_while_nonempty == 0 && mixed.lost == 0 &&
                    mixed.dup == 0 && mixed.premature_exits_while_nonempty == 0;
    return ok ? 0 : 1;
}
