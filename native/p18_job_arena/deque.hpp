// 【职责】固定容量 Chase–Lev 队列。仅所属线程 push/pop，另一执行线程只 steal。
// 【上下游】只传无指针的整数片编号；读写槽均原子，不搬运用户数据或执行远程任务。
// 【不变量】同一时刻最多两工；所有待做片在一轮结束后才复用。无需等待旧数组释放。
// 【修改指南】最后一片由 top 的 CAS 决胜。不可降级 top/bottom 的 seq_cst 内存序，也不要把槽改回普通对象。
#pragma once
#include <array>
#include <atomic>
#include <cstdint>
namespace p18::jobs {
enum class StealStatus : std::uint8_t { ok, empty, abort };
class Deque {
    static constexpr std::int64_t capacity = 16384;
    alignas(64) std::atomic<std::int64_t> top{1};
    alignas(64) std::atomic<std::int64_t> bottom{1};
    std::array<std::atomic<std::uint32_t>, capacity> entry{};

   public:
    bool push(std::uint32_t id) noexcept {
        const auto b = bottom.load(std::memory_order_relaxed);
        if (b - top.load(std::memory_order_acquire) >= capacity) {
          return false;
        }
        entry[b & (capacity - 1)].store(id, std::memory_order_relaxed);
        bottom.store(b + 1, std::memory_order_release);
        return true;
    }
    bool pop(std::uint32_t& id) noexcept {
        const auto b = bottom.load(std::memory_order_relaxed) - 1;
        bottom.store(b, std::memory_order_seq_cst);
        auto t = top.load(std::memory_order_seq_cst);
        if (t > b) {
            bottom.store(b + 1, std::memory_order_relaxed);
            return false;
        }
        const auto item = entry[b & (capacity - 1)].load(std::memory_order_relaxed);
        if (t < b) {
            id = item;
            return true;
        }
        const bool won = top.compare_exchange_strong(
            t, t + 1, std::memory_order_seq_cst, std::memory_order_relaxed);
        bottom.store(b + 1, std::memory_order_relaxed);
        if (won) {
            id = item;
        }
        return won;
    }
    StealStatus steal_status(std::uint32_t& id) noexcept {
        auto t = top.load(std::memory_order_seq_cst);
        const auto b = bottom.load(std::memory_order_seq_cst);
        if (t >= b) {
            return StealStatus::empty;
        }
        const auto item = entry[t & (capacity - 1)].load(std::memory_order_relaxed);
        if (!top.compare_exchange_strong(t, t + 1, std::memory_order_seq_cst,
                                         std::memory_order_relaxed)) {
            return StealStatus::abort;
        }
        id = item;
        return StealStatus::ok;
    }
    bool steal(std::uint32_t& id) noexcept {
        for (;;) {
            const auto status = steal_status(id);
            if (status == StealStatus::ok) {
                return true;
            }
            if (status == StealStatus::empty) {
                return false;
            }
        }
    }
    bool lockfree() const noexcept {
        return top.is_lock_free() && bottom.is_lock_free() && entry.front().is_lock_free();
    }
};
}  // namespace p18::jobs
