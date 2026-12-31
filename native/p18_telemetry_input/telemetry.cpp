// 【职责】2 工 SPSC、JIT 等待预算和 RFC3550 一阶抖动；数据为动作而非原按键。
// 【上下游】采集/展示各有一个所有者，接收后立即发布结果，不读任何外部窗口。
// 【不变量】定长、发布/消费成对 acquire-release；只用原子读写，不在热路分配。
// 【修改指南】把服务端、浏览器、原生输入和真实扫描分别标示，时间不能混用。
#include "l170_focus_guard.h"

#include <algorithm>
#include <cmath>
#include <new>
namespace {
using p18_internal::Queue;

int pop_pending_up(Queue& q, P18Pulse* x) {
    uint64_t mask = q.pending_up_mask.load(std::memory_order_acquire);
    while (mask != 0u) {
        const uint64_t bit = mask & (~mask + 1u);
        if (!q.pending_up_mask.compare_exchange_weak(
                mask, mask & ~bit, std::memory_order_acq_rel, std::memory_order_acquire)) {
            continue;
        }
        const uint64_t at_ns = q.pending_up_at_ns.load(std::memory_order_acquire);
        if (bit == (uint64_t{1} << 0)) {
            *x = P18Pulse{at_ns, 0u, 2u};
            return 1;
        }
        if (bit == (uint64_t{1} << 1)) {
            *x = P18Pulse{at_ns, 0u, 4u};
            return 1;
        }
        mask &= ~bit;
    }
    return 0;
}

void discard_stale_slots(Queue& q, uint64_t min_epoch) {
    const uint32_t orig = q.head.load(std::memory_order_relaxed);
    uint32_t r = orig;
    const uint32_t t = q.tail.load(std::memory_order_acquire);
    while (r != t && q.slot_epoch[r % 256u] < min_epoch) {
        ++r;
    }
    if (r != orig) {
        q.head.store(r, std::memory_order_release);
    }
}
}  // namespace
void* p18_queue_get_witness(void* p) {
    if (!p) {
        return nullptr;
    }
    return static_cast<Queue*>(p)->witness.load(std::memory_order_acquire);
}
extern "C" void* p18_pulse_create() { return new (std::nothrow) Queue(); }
extern "C" void p18_pulse_destroy(void* p) { delete static_cast<Queue*>(p); }
extern "C" int p18_witness_attach_queue(void* p, void* witness) {
    if (!p) {
        return 0;
    }
    static_cast<Queue*>(p)->witness.store(witness, std::memory_order_release);
    return 1;
}
extern "C" int p18_pulse_push(void* p, P18Pulse x) {
    if (!p || x.action < 1 || x.action > 4 || !x.at_ns) {
        return 0;
    }
    auto& q = *static_cast<Queue*>(p);
    if (void* witness = q.witness.load(std::memory_order_acquire)) {
        const uint32_t slot = (x.action <= 2u) ? 0u : 1u;
        const uint8_t is_press = ((x.action & 1u) != 0u) ? 1u : 0u;
        p18_witness_record_action(witness, slot, is_press, x.at_ns);
    }
    const uint64_t push_epoch = q.focus_epoch.load(std::memory_order_acquire);
    const uint64_t bit = (x.action <= 2u) ? (uint64_t{1} << 0) : (uint64_t{1} << 1);
    const bool is_up = (x.action == 2u || x.action == 4u);
    if (is_up) {
        q.active_mask.fetch_and(~bit, std::memory_order_release);
    } else {
        q.pending_up_mask.fetch_and(~bit, std::memory_order_release);
        q.active_mask.fetch_or(bit, std::memory_order_release);
    }
    const uint32_t w = q.tail.load(std::memory_order_relaxed);
    if (w - q.head.load(std::memory_order_acquire) >= 256u) {
        q.drops.fetch_add(1u, std::memory_order_relaxed);
        if (is_up && q.focus_epoch.load(std::memory_order_acquire) == push_epoch) {
            q.pending_up_at_ns.store(x.at_ns, std::memory_order_release);
            q.pending_up_mask.fetch_or(bit, std::memory_order_release);
        }
        return 0;
    }
    const uint32_t idx = w % 256u;
    q.data[idx] = x;
    q.slot_epoch[idx] = push_epoch;
    q.tail.store(w + 1u, std::memory_order_release);
    return 1;
}
extern "C" int p18_pulse_pop(void* p, P18Pulse* x) {
    if (!p || !x) {
        return 0;
    }
    auto& q = *static_cast<Queue*>(p);
    if (q.pending_reset.exchange(0u, std::memory_order_acq_rel) != 0u) {
        const uint64_t epoch = q.focus_epoch.load(std::memory_order_acquire);
        const uint64_t at_ns = q.reset_at_ns.load(std::memory_order_acquire);
        discard_stale_slots(q, epoch);
        *x = P18Pulse{at_ns, static_cast<uint32_t>(epoch), P18_ACTION_FOCUS_RESET};
        return 1;
    }
    const uint64_t current_epoch = q.focus_epoch.load(std::memory_order_acquire);
    const uint32_t orig = q.head.load(std::memory_order_relaxed);
    uint32_t r = orig;
    const uint32_t t = q.tail.load(std::memory_order_acquire);
    while (r != t) {
        const uint32_t idx = r % 256u;
        if (q.slot_epoch[idx] < current_epoch) {
            ++r;
            continue;
        }
        *x = q.data[idx];
        q.head.store(r + 1u, std::memory_order_release);
        return 1;
    }
    if (r != orig) {
        q.head.store(r, std::memory_order_release);
    }
    return pop_pending_up(q, x);
}
extern "C" uint64_t p18_pulse_drops(void* p) {
    if (!p) {
      return 0;
    }
    return static_cast<Queue*>(p)->drops.load();
}
extern "C" double p18_frame_wait_ms(double period, double cpu, double safety) {
    if (!std::isfinite(period) || !std::isfinite(cpu) || !std::isfinite(safety) ||
        period <= 0.0 || period > 250.0 || cpu < 0.0 || safety < 0.0) {
      return 0.0;
    }
    if (cpu >= period || safety >= period - cpu) {
      return 0.0;
    }
    return std::clamp(period - cpu - safety, 0.0, period);
}
extern "C" double p18_arrival_jitter(double j, double diff) {
    if (!std::isfinite(j) || !std::isfinite(diff) || j < 0.0) {
      return -1.0;
    }
    return j + (std::abs(diff) - j) / 16.0;
}
