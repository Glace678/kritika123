// 【职责】定义内部 SPSC 扩展队列布局、无锁按键位图、失焦世代号与光标释放桥接口。
// 【上下游】仅由 telemetry.cpp、foreground_mouse.cpp、l170_focus_guard.cpp 与探针包含。
// 【不变量】热路零堆分配零锁；与公开 P18Pulse ABI 解耦；不暴露全局系统钩子。
// 【修改指南】新增字段须保持缓存行对齐，改动后须过 l170-focus-probe 与 TSan 验证。
#pragma once

#include "telemetry.h"

#include <array>
#include <atomic>
#include <cstdint>

namespace p18_internal {

struct Queue {
    alignas(64) std::atomic<uint32_t> head{};
    alignas(64) std::atomic<uint32_t> tail{};
    std::array<P18Pulse, 256> data{};
    std::array<uint64_t, 256> slot_epoch{};
    std::atomic<uint64_t> drops{};
    std::atomic<void*> witness{nullptr};

    alignas(64) std::atomic<uint64_t> active_mask{0};
    std::atomic<uint64_t> focus_epoch{0};
    std::atomic<uint32_t> pending_reset{0};
    std::atomic<uint64_t> reset_at_ns{0};
    std::atomic<uint64_t> pending_up_mask{0};
    std::atomic<uint64_t> pending_up_at_ns{0};
    std::atomic<uint32_t> clip_active{0};
    std::atomic<uint32_t> clip_release_count{0};
    std::atomic<uint32_t> last_foreground_owned{0};
};

using ClipReleaseHook = void (*)(void* window, void* user_data);

void set_clip_release_hook(ClipReleaseHook hook, void* user_data);
uint32_t clip_active(const void* queue);
uint32_t clip_release_count(const void* queue);
void set_foreground_owned(void* queue, uint32_t owned);
bool recover_focus_loss_if_needed(void* queue, void* window, uint64_t at_ns);

}  // namespace p18_internal
