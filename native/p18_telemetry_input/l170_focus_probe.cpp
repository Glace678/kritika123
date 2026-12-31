// 【职责】验证 200 次失焦清空、光标裁剪释放、256 槽队满 UP/复位保底与多线程并发无竞态。
// 【上下游】直接链接 telemetry/foreground_mouse/l170_focus_guard 源码并输出结构化指标。
// 【不变量】仅测 Linux 沙箱状态机与内部释放钩子，不宣称替代 Windows 实机 GetClipCursor 复验。
// 【修改指南】任一残留非零或断言失败须返回非零退出码；须同时通过 TSan 与 ASan 检查。
#include "l170_focus_guard.h"

#include <atomic>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <thread>

namespace {

constexpr uint32_t kWmKillFocus = 0x0008u;
constexpr uint32_t kWmActivateApp = 0x001Cu;
constexpr uint32_t kWmCancelMode = 0x001Fu;
constexpr uint32_t kWmNcActivate = 0x0086u;
constexpr uint32_t kWmCaptureChanged = 0x0215u;

struct HookState {
    std::atomic<uint32_t> calls{0};
    std::atomic<void*> last_window{nullptr};
};

void on_clip_release(void* window, void* user_data) {
    auto* state = static_cast<HookState*>(user_data);
    state->last_window.store(window, std::memory_order_release);
    state->calls.fetch_add(1u, std::memory_order_acq_rel);
}

void trigger_focus_loss_variant(void* q, void* win, uint32_t idx, uint64_t ts) {
    const uint32_t mode = idx % 6u;
    if (mode == 0u) {
        p18_handle_window_focus_msg(q, win, kWmActivateApp, 0u, ts);
    } else if (mode == 1u) {
        p18_handle_window_focus_msg(q, win, kWmKillFocus, 0u, ts);
    } else if (mode == 2u) {
        p18_handle_window_focus_msg(q, win, kWmCaptureChanged, 0u, ts);
    } else if (mode == 3u) {
        p18_handle_window_focus_msg(q, win, kWmCancelMode, 0u, ts);
    } else if (mode == 4u) {
        p18_handle_window_focus_msg(q, win, kWmNcActivate, 0u, ts);
    } else {
        p18_route_owned_mouse(q, win, nullptr, ts);
    }
}

void apply_consumer_event(uint32_t& key_mask, const P18Pulse& ev) {
    if (ev.action == 1u) {
        key_mask |= 1u;
    } else if (ev.action == 2u) {
        key_mask &= ~1u;
    } else if (ev.action == 3u) {
        key_mask |= 2u;
    } else if (ev.action == 4u) {
        key_mask &= ~2u;
    } else if (ev.action == P18_ACTION_FOCUS_RESET) {
        key_mask = 0u;
    }
}

void run_focus_loss_step(
    void* q, void* win, HookState& hook, uint32_t i, uint32_t& serial,
    uint32_t& stuck_keys, uint32_t& stuck_clips, uint32_t& consumer_stuck_drain) {
    const uint64_t base_ts = (uint64_t{i} + 1u) * 1000000u;
    p18_clip_cursor_owned(q, win, 1);
    p18_pulse_push(q, P18Pulse{base_ts + 1u, ++serial, 1u});
    p18_pulse_push(q, P18Pulse{base_ts + 2u, ++serial, 3u});
    p18_set_logical_key_state(q, 2u, 1, base_ts + 3u);
    p18_set_logical_key_state(q, 17u, 1, base_ts + 4u);
    p18_set_logical_key_state(q, 63u, 1, base_ts + 5u);

    if (p18_handle_window_focus_msg(q, win, kWmActivateApp, 1u, base_ts + 6u) != 0 ||
        p18_handle_window_focus_msg(q, win, kWmNcActivate, 1u, base_ts + 7u) != 0) {
        ++stuck_keys;
        return;
    }

    const uint32_t before_calls = hook.calls.load(std::memory_order_acquire);
    const uint32_t before_releases = p18_internal::clip_release_count(q);
    trigger_focus_loss_variant(q, win, i, base_ts + 10u);

    uint32_t consumer_key_mask = 3u;
    P18Pulse ev{};
    const int popped = p18_pulse_pop(q, &ev);
    const bool reset_ok =
        popped == 1 && ev.action == P18_ACTION_FOCUS_RESET && ev.serial == i + 1u;
    if (popped == 1) {
        apply_consumer_event(consumer_key_mask, ev);
    }
    if (p18_logical_key_mask(q) != 0u || !reset_ok || p18_focus_epoch(q) != i + 1u) {
        ++stuck_keys;
    }
    const bool clip_ok = p18_internal::clip_active(q) == 0u &&
                         hook.calls.load(std::memory_order_acquire) == before_calls + 1u &&
                         p18_internal::clip_release_count(q) == before_releases + 1u;
    if (!clip_ok) {
        ++stuck_clips;
    }
    while (p18_pulse_pop(q, &ev)) {
        apply_consumer_event(consumer_key_mask, ev);
    }
    if (consumer_key_mask != 0u) {
        ++consumer_stuck_drain;
    }
}

bool run_focus_loss_200(
    uint32_t& stuck_keys, uint32_t& stuck_clips, uint32_t& consumer_stuck_drain,
    uint64_t& final_epoch) {
    void* q = p18_pulse_create();
    if (!q) {
        return false;
    }
    HookState hook{};
    p18_internal::set_clip_release_hook(on_clip_release, &hook);
    int fake_hwnd = 42;
    void* win = &fake_hwnd;
    uint32_t serial = 0u;
    stuck_keys = 0u;
    stuck_clips = 0u;
    consumer_stuck_drain = 0u;

    for (uint32_t i = 0u; i < 200u; ++i) {
        run_focus_loss_step(
            q, win, hook, i, serial, stuck_keys, stuck_clips, consumer_stuck_drain);
    }

    final_epoch = p18_focus_epoch(q);
    p18_internal::set_clip_release_hook(nullptr, nullptr);
    p18_pulse_destroy(q);
    return stuck_keys == 0u && stuck_clips == 0u && consumer_stuck_drain == 0u &&
           final_epoch == 200u;
}

bool verify_multi_focus_loss_eviction(void* q) {
    p18_pulse_push(q, P18Pulse{401u, 150u, 1u});
    p18_on_focus_lost(q, nullptr, 410u, P18_FOCUS_LOSS_KILLFOCUS);
    p18_pulse_push(q, P18Pulse{420u, 151u, 3u});
    p18_on_focus_lost(q, nullptr, 430u, P18_FOCUS_LOSS_CANCELMODE);
    p18_pulse_push(q, P18Pulse{440u, 201u, 1u});
    p18_pulse_push(q, P18Pulse{441u, 202u, 2u});

    P18Pulse ev{};
    const bool multi_reset_ok = p18_pulse_pop(q, &ev) == 1 &&
                                ev.action == P18_ACTION_FOCUS_RESET && ev.serial == 3u;
    const bool first_new_ok =
        p18_pulse_pop(q, &ev) == 1 && ev.serial == 201u && ev.action == 1u;
    const bool second_new_ok =
        p18_pulse_pop(q, &ev) == 1 && ev.serial == 202u && ev.action == 2u;
    const bool drained_ok = p18_pulse_pop(q, &ev) == 0;
    return multi_reset_ok && first_new_ok && second_new_ok && drained_ok;
}

bool run_new_epoch_preservation(uint32_t& new_epoch_preserved) {
    new_epoch_preserved = 0u;
    void* q = p18_pulse_create();
    if (!q) {
        return false;
    }
    p18_pulse_push(q, P18Pulse{100u, 1u, 1u});
    p18_pulse_push(q, P18Pulse{101u, 2u, 3u});
    p18_on_focus_lost(q, nullptr, 200u, P18_FOCUS_LOSS_DEACTIVATE);

    const P18Pulse expected[] = {
        {301u, 101u, 1u},
        {302u, 102u, 2u},
        {303u, 103u, 3u},
        {304u, 104u, 4u},
    };
    for (const auto& pulse : expected) {
        if (p18_pulse_push(q, pulse) != 1) {
            p18_pulse_destroy(q);
            return false;
        }
    }

    P18Pulse ev{};
    uint32_t consumer_mask = 3u;
    if (p18_pulse_pop(q, &ev) != 1 || ev.action != P18_ACTION_FOCUS_RESET || ev.serial != 1u) {
        p18_pulse_destroy(q);
        return false;
    }
    apply_consumer_event(consumer_mask, ev);
    for (const auto& want : expected) {
        if (p18_pulse_pop(q, &ev) != 1 || ev.at_ns != want.at_ns || ev.serial != want.serial ||
            ev.action != want.action) {
            p18_pulse_destroy(q);
            return false;
        }
        apply_consumer_event(consumer_mask, ev);
    }
    const bool single_ok = p18_pulse_pop(q, &ev) == 0 && consumer_mask == 0u;
    const bool multi_ok = single_ok && verify_multi_focus_loss_eviction(q);
    p18_pulse_destroy(q);

    new_epoch_preserved = multi_ok ? 1u : 0u;
    return new_epoch_preserved == 1u;
}

bool run_queue_full_preservation(uint32_t& up_stuck, uint32_t& reset_delivered) {
    void* q = p18_pulse_create();
    if (!q) {
        return false;
    }
    for (uint32_t i = 0u; i < 256u; ++i) {
        const uint32_t action = (i % 2u == 0u) ? 1u : 3u;
        if (p18_pulse_push(q, P18Pulse{1000u + i, i + 1u, action}) != 1) {
            p18_pulse_destroy(q);
            return false;
        }
    }
    const int up_left = p18_pulse_push(q, P18Pulse{5000u, 257u, 2u});
    const int up_right = p18_pulse_push(q, P18Pulse{5001u, 258u, 4u});
    const bool immediate_zero =
        up_left == 0 && up_right == 0 && p18_pulse_drops(q) == 2u && p18_logical_key_mask(q) == 0u;

    uint32_t consumer_mask = 0u;
    P18Pulse ev{};
    while (p18_pulse_pop(q, &ev)) {
        apply_consumer_event(consumer_mask, ev);
    }
    up_stuck = (!immediate_zero || consumer_mask != 0u) ? 1u : 0u;

    for (uint32_t i = 0u; i < 256u; ++i) {
        p18_pulse_push(q, P18Pulse{9000u + i, i + 1u, 1u});
    }
    p18_on_focus_lost(q, nullptr, 12000u, P18_FOCUS_LOSS_DEACTIVATE);
    consumer_mask = 1u;
    const int got_reset = p18_pulse_pop(q, &ev);
    if (got_reset == 1) {
        apply_consumer_event(consumer_mask, ev);
    }
    while (p18_pulse_pop(q, &ev)) {
        apply_consumer_event(consumer_mask, ev);
    }
    reset_delivered = (got_reset == 1 && ev.action == P18_ACTION_FOCUS_RESET &&
                       ev.at_ns == 12000u && p18_logical_key_mask(q) == 0u &&
                       consumer_mask == 0u)
                          ? 1u
                          : 0u;
    p18_pulse_destroy(q);
    return up_stuck == 0u && reset_delivered == 1u;
}

bool run_concurrent_stress() {
    void* q = p18_pulse_create();
    if (!q) {
        return false;
    }
    std::atomic<bool> done{false};
    int fake_hwnd = 7;
    void* win = &fake_hwnd;

    std::thread producer([&] {
        for (uint32_t i = 1u; i <= 4000u; ++i) {
            const uint32_t action = (i % 4u) + 1u;
            p18_pulse_push(q, P18Pulse{i * 100u, i, action});
            p18_set_logical_key_state(q, (i % 62u) + 2u, (i % 2u) == 0u ? 1 : 0, i * 100u);
        }
        done.store(true, std::memory_order_release);
    });

    std::thread focus_breaker([&] {
        uint32_t iter = 0u;
        while (!done.load(std::memory_order_acquire)) {
            ++iter;
            p18_clip_cursor_owned(q, win, 1);
            trigger_focus_loss_variant(q, win, iter, 500000u + iter);
        }
    });

    std::thread consumer([&] {
        P18Pulse ev{};
        while (!done.load(std::memory_order_acquire)) {
            while (p18_pulse_pop(q, &ev)) {
            }
            (void)p18_logical_key_mask(q);
            (void)p18_focus_epoch(q);
        }
    });

    producer.join();
    focus_breaker.join();
    consumer.join();

    p18_on_focus_lost(q, win, 9999999u, P18_FOCUS_LOSS_DEACTIVATE);
    const bool clean = p18_logical_key_mask(q) == 0u && p18_internal::clip_active(q) == 0u;
    p18_pulse_destroy(q);
    return clean;
}

}  // namespace

int main() {
    uint32_t stuck_keys = 200u;
    uint32_t stuck_clips = 200u;
    uint32_t consumer_stuck_drain = 200u;
    uint64_t final_epoch = 0u;
    uint32_t new_epoch_preserved = 0u;
    uint32_t up_stuck = 1u;
    uint32_t reset_delivered = 0u;

    const bool ok_focus =
        run_focus_loss_200(stuck_keys, stuck_clips, consumer_stuck_drain, final_epoch);
    const bool ok_new_epoch = run_new_epoch_preservation(new_epoch_preserved);
    const bool ok_full = run_queue_full_preservation(up_stuck, reset_delivered);
    const bool ok_tsan = run_concurrent_stress();

    std::printf(
        "stuck_after_focus_loss=%u/200 consumer_stuck_after_focus_loss_drain=%u/200 "
        "clip_cursor_stuck=%u/200 focus_epoch=%llu new_epoch_preserved=%u "
        "queue_full_up_stuck=%u queue_full_reset_delivered=%u concurrent_clean=%u\n",
        stuck_keys, consumer_stuck_drain, stuck_clips, (unsigned long long)final_epoch,
        new_epoch_preserved, up_stuck, reset_delivered, ok_tsan ? 1u : 0u);
    return (ok_focus && ok_new_epoch && ok_full && ok_tsan) ? 0 : 1;
}
