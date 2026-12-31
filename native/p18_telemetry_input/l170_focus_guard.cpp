// 【职责】实现失焦原子清空、世代号递增、Win32 失焦消息路由与自有窗口光标裁剪释放。
// 【上下游】被宿主 WndProc、foreground_mouse 自愈兜底与 l170_focus_probe 调用。
// 【不变量】全原子无锁无堆分配；仅作用于自有前台窗口；绝不注册全局钩子或后台采集。
// 【修改指南】Linux 仅验证内部释放钩子路径，Windows 实机 ClipCursor 须在宿主环境复验。
#include "l170_focus_guard.h"

#ifdef _WIN32
#ifndef NOMINMAX
#define NOMINMAX
#endif
#include <windows.h>
#endif

namespace {

constexpr uint32_t kWmKillFocus = 0x0008u;
constexpr uint32_t kWmActivateApp = 0x001Cu;
constexpr uint32_t kWmCancelMode = 0x001Fu;
constexpr uint32_t kWmNcActivate = 0x0086u;
constexpr uint32_t kWmCaptureChanged = 0x0215u;

std::atomic<p18_internal::ClipReleaseHook> g_release_hook{nullptr};
std::atomic<void*> g_release_user_data{nullptr};

#ifdef _WIN32
bool is_owned_foreground(HWND w) {
    if (!w || !IsWindowVisible(w) || GetForegroundWindow() != w) {
        return false;
    }
    DWORD pid = 0;
    GetWindowThreadProcessId(w, &pid);
    return pid == GetCurrentProcessId();
}
#endif

void release_cursor_and_capture(p18_internal::Queue& q, void* window) {
    q.clip_active.store(0u, std::memory_order_release);
    q.clip_release_count.fetch_add(1u, std::memory_order_relaxed);
#ifdef _WIN32
    (void)window;
    ClipCursor(nullptr);
    ReleaseCapture();
#else
    auto hook = g_release_hook.load(std::memory_order_acquire);
    if (hook) {
        void* user_data = g_release_user_data.load(std::memory_order_acquire);
        hook(window, user_data);
    }
#endif
}

}  // namespace

namespace p18_internal {

void set_clip_release_hook(ClipReleaseHook hook, void* user_data) {
    if (hook) {
        g_release_user_data.store(user_data, std::memory_order_release);
        g_release_hook.store(hook, std::memory_order_release);
    } else {
        g_release_hook.store(nullptr, std::memory_order_release);
        g_release_user_data.store(nullptr, std::memory_order_release);
    }
}

uint32_t clip_active(const void* queue) {
    if (!queue) {
        return 0u;
    }
    return static_cast<const Queue*>(queue)->clip_active.load(std::memory_order_acquire);
}

uint32_t clip_release_count(const void* queue) {
    if (!queue) {
        return 0u;
    }
    return static_cast<const Queue*>(queue)->clip_release_count.load(std::memory_order_acquire);
}

void set_foreground_owned(void* queue, uint32_t owned) {
    if (!queue) {
        return;
    }
    static_cast<Queue*>(queue)->last_foreground_owned.store(owned, std::memory_order_release);
}

bool recover_focus_loss_if_needed(void* queue, void* window, uint64_t at_ns) {
    if (!queue) {
        return false;
    }
    auto& q = *static_cast<Queue*>(queue);
    const uint32_t was_owned = q.last_foreground_owned.exchange(0u, std::memory_order_acq_rel);
    const uint64_t mask = q.active_mask.load(std::memory_order_acquire);
    const uint32_t clipped = q.clip_active.load(std::memory_order_acquire);
    if (was_owned != 0u || mask != 0u || clipped != 0u) {
        p18_on_focus_lost(queue, window, at_ns, P18_FOCUS_LOSS_ROUTE_FALLBACK);
        return true;
    }
    return false;
}

}  // namespace p18_internal

extern "C" int p18_on_focus_lost(void* queue, void* window, uint64_t at_ns, uint32_t reason) {
    if (!queue) {
        return 0;
    }
    (void)reason;
    auto& q = *static_cast<p18_internal::Queue*>(queue);
    q.active_mask.store(0u, std::memory_order_release);
    q.pending_up_mask.store(0u, std::memory_order_release);
    q.last_foreground_owned.store(0u, std::memory_order_release);
    q.reset_at_ns.store(at_ns, std::memory_order_release);
    q.focus_epoch.fetch_add(1u, std::memory_order_acq_rel);
    q.pending_reset.store(1u, std::memory_order_release);
    release_cursor_and_capture(q, window);
    return 1;
}

extern "C" int p18_handle_window_focus_msg(
    void* queue, void* window, uint32_t msg, uintptr_t wparam, uint64_t at_ns) {
    if (!queue) {
        return 0;
    }
    uint32_t reason = 0u;
    if (msg == kWmActivateApp || msg == kWmNcActivate) {
        if (wparam == 0u) {
            reason = P18_FOCUS_LOSS_DEACTIVATE;
        }
    } else if (msg == kWmKillFocus) {
        reason = P18_FOCUS_LOSS_KILLFOCUS;
    } else if (msg == kWmCaptureChanged) {
        reason = P18_FOCUS_LOSS_CAPTURECHANGED;
    } else if (msg == kWmCancelMode) {
        reason = P18_FOCUS_LOSS_CANCELMODE;
    }
    if (reason == 0u) {
        return 0;
    }
    return p18_on_focus_lost(queue, window, at_ns, reason);
}

extern "C" int p18_set_logical_key_state(void* queue, uint32_t slot, int pressed, uint64_t at_ns) {
    if (!queue || slot >= 64u) {
        return 0;
    }
    (void)at_ns;
    auto& q = *static_cast<p18_internal::Queue*>(queue);
    const uint64_t bit = uint64_t{1} << slot;
    if (pressed != 0) {
        q.pending_up_mask.fetch_and(~bit, std::memory_order_release);
        q.active_mask.fetch_or(bit, std::memory_order_release);
    } else {
        q.active_mask.fetch_and(~bit, std::memory_order_release);
    }
    return 1;
}

extern "C" uint64_t p18_logical_key_mask(void* queue) {
    if (!queue) {
        return 0u;
    }
    return static_cast<p18_internal::Queue*>(queue)->active_mask.load(std::memory_order_acquire);
}

extern "C" uint64_t p18_focus_epoch(void* queue) {
    if (!queue) {
        return 0u;
    }
    return static_cast<p18_internal::Queue*>(queue)->focus_epoch.load(std::memory_order_acquire);
}

extern "C" int p18_clip_cursor_owned(void* queue, void* window, int enable) {
    if (!queue) {
        return 0;
    }
    auto& q = *static_cast<p18_internal::Queue*>(queue);
    if (enable == 0) {
        release_cursor_and_capture(q, window);
        return 1;
    }
#ifdef _WIN32
    auto w = static_cast<HWND>(window);
    if (!is_owned_foreground(w)) {
        release_cursor_and_capture(q, window);
        return 0;
    }
    RECT rc{};
    if (!GetClientRect(w, &rc)) {
        return 0;
    }
    MapWindowPoints(w, nullptr, reinterpret_cast<POINT*>(&rc), 2);
    if (rc.right <= rc.left || rc.bottom <= rc.top || ClipCursor(&rc) == FALSE) {
        return 0;
    }
    q.clip_active.store(1u, std::memory_order_release);
    return 1;
#else
    if (!window) {
        return 0;
    }
    q.clip_active.store(1u, std::memory_order_release);
    return 1;
#endif
}
