// 【职责】在可复算的自有离屏渲染、两个真实线程和真实时钟上比较两种展示队列。
// 【上下游】输入线程按 120 Hz 窗口注入无文本动作；消费者实际涂 64×32 帧并按时展示到内存。
// 【不变量】不是原 D3D9/显示器；时间由单调时钟和真实写入取得，不能声称少了几个真机帧。
// 【修改指南】必须保留输入个数、漏/重复、控制基线和队列深度，不能只报赢家。
#include <algorithm>
#include <array>
#include <chrono>
#include <cmath>
#include <cstdio>
#include <cstdlib>
#include <thread>

#include "telemetry.h"
using Clock = std::chrono::steady_clock;
using Ns = std::chrono::nanoseconds;
namespace {
constexpr unsigned cycles = 32;
constexpr int64_t period = 8333333;
uint64_t now() { return std::chrono::duration_cast<Ns>(Clock::now().time_since_epoch()).count(); }
void until(uint64_t t) { std::this_thread::sleep_until(Clock::time_point(Ns(t))); }
struct Surface {
    std::array<uint32_t, 2048> colour{};
    P18Pulse event{};
};
void paint(Surface& s, P18Pulse p) {
    s.event = p;
    for (unsigned i = 0; i < s.colour.size(); i++) {
      s.colour[i] = 0xff203044u + (i % 13u) * 0x100u;
    }
    s.colour[128 + (p.serial % 32u)] =
        0xffb7daca;  // a small neutral marker only; no full-screen flashes
}
struct Result {
    double p50, p95, max, mean_cpu;
    unsigned count, late;
    uint64_t drops;
    uint32_t pixels;
};
Result run(bool jit) {
    void* q = p18_pulse_create();
    if (!q) {
      std::exit(2);
    }
    const uint64_t origin = now() + 3000000;
    std::thread source([&] {
        for (unsigned i = 0; i < cycles; i++) {
            until(origin + i * period + period / 2);
            P18Pulse e{now(), i + 1, 1};
            if (!p18_pulse_push(q, e)) {
              std::exit(3);
            }
        }
    });
    std::array<Surface, 2> fifo{};
    std::array<bool, cycles> seen{};
    std::array<double, cycles> delays{};
    P18Pulse latest{};
    double cost = .2, total = 0;
    unsigned count = 0, late = 0;
    uint32_t pixels = 0;
    for (unsigned i = 0; i < cycles + 4; i++) {
        uint64_t start = origin + i * period;
        double wait = 0;
        if (jit) {
          wait = p18_frame_wait_ms(period / 1e6, cost, 1.0);
        }
        until(start + uint64_t(wait * 1e6));
        P18Pulse pulse{};
        while (p18_pulse_pop(q, &pulse)) {
          latest = pulse;
        }
        auto t = now();
        Surface& new_frame = fifo[i % 2];
        paint(new_frame, latest);
        auto end = now();
        double observed = (end - t) / 1e6;
        cost = .8 * cost + .2 * observed;
        total += observed;
        until(start + period);
        auto presented = now();
        if (presented > start + period + 1000000) {
          late++;
        }
        unsigned selected = i % 2;
        if (!jit) {
          selected = (i + 1) % 2;
        }
        auto& frame = fifo[selected];
        const auto e = frame.event;
        pixels ^= frame.colour[128 + (e.serial % 32u)] + i;
        if (e.serial && !seen[e.serial - 1]) {
            seen[e.serial - 1] = true;
            delays[count++] = (presented - e.at_ns) / 1e6;
        }
    }
    source.join();
    auto drops = p18_pulse_drops(q);
    p18_pulse_destroy(q);
    if (!count) {
      std::exit(4);
    }
    std::sort(delays.begin(), delays.begin() + count);
    return {delays[(count - 1) / 2],
            delays[unsigned(std::ceil(count * .95)) - 1],
            delays[count - 1],
            total / (cycles + 4),
            count,
            late,
            drops,
            pixels};
}
void print(const char* name, Result s) {
    std::printf(
        "\"%s\":{\"observed\":%u,\"input_count\":%u,\"p50_ms\":%.5f,\"p95_ms\":%.5f,\"max_ms\":%.5f,"
        "\"mean_paint_cpu_ms\":%.6f,\"deadline_overshoots_over_1ms\":%u,\"spsc_dropped\":%llu,\"marker_"
        "check\":%u}",
        name, s.count, cycles, s.p50, s.p95, s.max, s.mean_cpu, s.late, (unsigned long long)s.drops,
        s.pixels);
}
}  // namespace
int main() {
    auto a = run(false), b = run(true);
    std::printf("{");
    print("start_sample_two_surface_fifo", a);
    std::printf(",");
    print("jit_latest_one_surface", b);
    std::printf(
        ",\"physical_photons_measured\":false,\"period_ms\":8.333333,\"p50_difference_ms\":%.5f}\n",
        a.p50 - b.p50);
    return (a.count >= cycles - 2 && b.count >= cycles - 2 && !a.drops && !b.drops) ? 0 : 5;
}
