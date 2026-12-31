// 【职责】2 工 SPSC、JIT 等待预算和 RFC3550 一阶抖动；数据为动作而非原按键。
// 【上下游】采集/展示各有一个所有者，接收后立即发布结果，不读任何外部窗口。
// 【不变量】定长、发布/消费成对 acquire-release；只用原子读写，不在热路分配。
// 【修改指南】把服务端、浏览器、原生输入和真实扫描分别标示，时间不能混用。
#include "telemetry.h"

#include <algorithm>
#include <array>
#include <atomic>
#include <cmath>
#include <new>
namespace {
struct Queue {
    alignas(64) std::atomic<uint32_t> head{};
    alignas(64) std::atomic<uint32_t> tail{};
    std::array<P18Pulse, 256> data{};
    std::atomic<uint64_t> drops{};
    std::atomic<void*> witness{nullptr};
};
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
    if (void* w = q.witness.load(std::memory_order_acquire)) {
        const uint32_t slot = (x.action <= 2u) ? 0u : 1u;
        const uint8_t is_press = ((x.action & 1u) != 0u) ? 1u : 0u;
        p18_witness_record_action(w, slot, is_press, x.at_ns);
    }
    auto w = q.tail.load(std::memory_order_relaxed);
    if (w - q.head.load(std::memory_order_acquire) >= 256) {
        q.drops.fetch_add(1, std::memory_order_relaxed);
        return 0;
    }
    q.data[w % 256u] = x;
    q.tail.store(w + 1, std::memory_order_release);
    return 1;
}
extern "C" int p18_pulse_pop(void* p, P18Pulse* x) {
    if (!p || !x) {
      return 0;
    }
    auto& q = *static_cast<Queue*>(p);
    auto r = q.head.load(std::memory_order_relaxed);
    if (r == q.tail.load(std::memory_order_acquire)) {
      return 0;
    }
    *x = q.data[r % 256u];
    q.head.store(r + 1, std::memory_order_release);
    return 1;
}
extern "C" uint64_t p18_pulse_drops(void* p) {
    if (!p) {
      return 0;
    }
    return static_cast<Queue*>(p)->drops.load();
}
extern "C" double p18_frame_wait_ms(double period, double cpu, double safety) {
    if (!std::isfinite(period + cpu + safety) || period <= 0 || period > 250 || cpu < 0 || safety < 0) {
      return 0;
    }
    return std::clamp(period - cpu - safety, 0.0, period);
}
extern "C" double p18_arrival_jitter(double j, double diff) {
    if (!std::isfinite(j + diff) || j < 0) {
      return -1;
    }
    return j + (std::abs(diff) - j) / 16.0;
}
