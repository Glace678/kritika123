// 【职责】双面 64 字节对齐帧池。所有切片由帧所有者预分，无热路径 new/free。
// 【输入输出】begin 仅在上轮二工 join/栅栏后调用；返回指针仅用到本面再次回收前。
// 【不变量】每面 128 KiB；也为受限内存环境设置硬上限，不自动退回系统堆。
// 【修改指南】扩大容量前核查水位；一次 O(1) 偏移归零不等于系统虚拟内存碎片整理。
#pragma once
#include <array>
#include <cstddef>
#include <cstdint>
#include <cstring>

#if defined(__SANITIZE_ADDRESS__)
#define P18_ARENA_HAS_ASAN 1
#elif defined(__has_feature)
#if __has_feature(address_sanitizer)
#define P18_ARENA_HAS_ASAN 1
#endif
#endif
#ifndef P18_ARENA_HAS_ASAN
#define P18_ARENA_HAS_ASAN 0
#endif

#if P18_ARENA_HAS_ASAN
#include <sanitizer/asan_interface.h>
#endif

namespace p18::jobs {
class FrameArena {
    static constexpr std::size_t capacity = 128 * 1024;
    struct alignas(64) Bank {
        std::array<std::byte, capacity> data{};
        std::size_t used{};
        std::uint64_t epoch{};
    };
    std::array<Bank, 2> banks{};
    std::size_t active{}, high{};

   public:
    FrameArena() = default;
    FrameArena(const FrameArena&) = delete;
    FrameArena& operator=(const FrameArena&) = delete;
    FrameArena(FrameArena&&) = delete;
    FrameArena& operator=(FrameArena&&) = delete;

    ~FrameArena() noexcept {
#if P18_ARENA_HAS_ASAN
        for (auto& b : banks) {
            ASAN_UNPOISON_MEMORY_REGION(b.data.data(), capacity);
        }
#endif
    }

    void begin(std::uint64_t frame) noexcept {
        active = static_cast<std::size_t>(frame & 1u);
        auto& b = banks[active];
#if P18_ARENA_HAS_ASAN
        ASAN_POISON_MEMORY_REGION(b.data.data(), capacity);
#elif defined(P18_ARENA_DEBUG_POISON)
        if (b.used > 0) {
            std::memset(b.data.data(), 0xDD, b.used);
        }
#endif
        b.used = 0;
        ++b.epoch;
    }

    void* get_aligned(std::size_t n, std::size_t align) noexcept {
        if (n == 0 || align == 0 || (align & (align - 1)) != 0 || align > alignof(Bank)) {
            return nullptr;
        }
        auto& b = banks[active];
        const std::size_t mask = align - 1;
        const std::size_t pad = (align - (b.used & mask)) & mask;
        const std::size_t rem = capacity - b.used;
        if (pad > rem || n > rem - pad) {
            return nullptr;
        }
        const std::size_t at = b.used + pad;
        b.used = at + n;
        if (b.used > high) {
            high = b.used;
        }
        std::byte* ptr = b.data.data() + at;
#if P18_ARENA_HAS_ASAN
        ASAN_UNPOISON_MEMORY_REGION(ptr, n);
#endif
        return ptr;
    }

    void* get(std::size_t n) noexcept { return get_aligned(n, alignof(Bank)); }
    std::size_t water() const noexcept { return high; }
    std::size_t used() const noexcept { return banks[active].used; }
    std::uint64_t current_epoch() const noexcept { return banks[active].epoch; }
    std::uint64_t bank_epoch(std::size_t bank) const noexcept { return banks[bank & 1u].epoch; }
    static constexpr std::size_t bank_capacity() noexcept { return capacity; }
};
}  // namespace p18::jobs
