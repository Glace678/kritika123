// 【职责】双面 64 字节对齐帧池。所有切片由帧所有者预分，无热路径 new/free。
// 【输入输出】begin 仅在上轮二工 join/栅栏后调用；返回指针仅用到本面再次回收前。
// 【不变量】每面 128 KiB；也为受限内存环境设置硬上限，不自动退回系统堆。
// 【修改指南】扩大容量前核查水位；一次 O(1) 偏移归零不等于系统虚拟内存碎片整理。
#pragma once
#include <array>
#include <cstddef>
#include <cstdint>
namespace p18::jobs {
class FrameArena {
    static constexpr std::size_t capacity = 128 * 1024;
    struct alignas(64) Bank {
        std::array<std::byte, capacity> data{};
        std::size_t used{};
    };
    std::array<Bank, 2> banks{};
    std::size_t active{}, high{};

   public:
    void begin(std::uint64_t frame) noexcept {
        active = frame & 1;
        banks[active].used = 0;
    }
    void* get(std::size_t n) noexcept {
        auto& b = banks[active];
        const auto at = (b.used + 63) & ~std::size_t(63);
        if (!n || n > capacity - at) {
          return nullptr;
        }
        b.used = at + n;
        if (b.used > high) {
          high = b.used;
        }
        return b.data.data() + at;
    }
    std::size_t water() const noexcept { return high; }
};
}  // namespace p18::jobs
