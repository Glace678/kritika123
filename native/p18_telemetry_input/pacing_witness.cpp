// 【职责】在可复算的自有离屏渲染、两个真实线程和真实时钟上比较两种展示队列。
// 【上下游】输入线程按 120 Hz 窗口注入无文本动作；消费者实际涂 64×32 帧并按时展示到内存。
// 【不变量】不是原 D3D9/显示器；时间由单调时钟防回拨差分取得，128 位累加与固定桶统计零漂移。
// 【修改指南】必须保留既有 JSON 键、输入个数、漏/重复、控制基线和队列深度，不能只报赢家。
#include <array>
#include <chrono>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <thread>
#include <vector>

#include "l170_monotonic_clock.h"
#include "l170_pacing_histogram.h"
#include "telemetry.h"

using Clock = std::chrono::steady_clock;
using Ns = std::chrono::nanoseconds;

namespace {

constexpr unsigned kDefaultCycles = 32;
constexpr unsigned kMinCycles = 4;
constexpr unsigned kMaxCycles = 1000000;
constexpr uint64_t kPeriodNs = 8333333ULL;

uint64_t now_ns() { return l170_monotonic_now_ns(); }
void until_ns(uint64_t t) { std::this_thread::sleep_until(Clock::time_point(Ns(t))); }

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
    L170PacingSummary summary{};
    double mean_cpu = 0.0;
    unsigned late = 0;
    uint64_t drops = 0;
    uint64_t clock_rollbacks = 0;
    uint32_t pixels = 0;
};

void produce_pulses(void* q, uint64_t origin, unsigned cycles) {
    for (unsigned i = 0; i < cycles; i++) {
        until_ns(origin + static_cast<uint64_t>(i) * kPeriodNs + kPeriodNs / 2ULL);
        P18Pulse e{now_ns(), i + 1, 1};
        if (!p18_pulse_push(q, e)) {
            std::exit(3);
        }
    }
}

struct RunState {
    std::array<Surface, 2> fifo{};
    std::vector<uint8_t> seen;
    P18Pulse latest{};
    double cost = 0.2;
    L170Uint128 total_cpu_ns{0, 0};
    uint64_t cpu_rollbacks = 0;
    unsigned late = 0;
    uint32_t pixels = 0;
};

void step_frame(void* q, void* hist, uint64_t origin, bool jit, unsigned cycles, unsigned i,
                RunState& st) {
    const uint64_t start = origin + static_cast<uint64_t>(i) * kPeriodNs;
    const double wait = jit ? p18_frame_wait_ms(kPeriodNs / 1e6, st.cost, 1.0) : 0.0;
    until_ns(start + static_cast<uint64_t>(wait * 1e6));
    P18Pulse pulse{};
    while (p18_pulse_pop(q, &pulse)) {
        st.latest = pulse;
    }
    const uint64_t t = now_ns();
    paint(st.fifo[i % 2], st.latest);
    const uint64_t cpu_ns = l170_monotonic_delta_ns(t, now_ns(), &st.cpu_rollbacks);
    st.total_cpu_ns = l170_u128_add_u64(st.total_cpu_ns, cpu_ns, nullptr);
    st.cost = 0.8 * st.cost + 0.2 * (static_cast<double>(cpu_ns) / 1e6);
    until_ns(start + kPeriodNs);
    const uint64_t presented = now_ns();
    if (presented > start + kPeriodNs + 1000000ULL) {
        st.late++;
    }
    const unsigned selected = jit ? (i % 2) : ((i + 1) % 2);
    const auto& frame = st.fifo[selected];
    const auto e = frame.event;
    st.pixels ^= frame.colour[128 + (e.serial % 32u)] + i;
    if (e.serial >= 1 && e.serial <= cycles && !st.seen[e.serial - 1]) {
        st.seen[e.serial - 1] = 1;
        l170_pacing_hist_record_span(hist, e.at_ns, presented);
    }
}

Result run(bool jit, unsigned cycles) {
    void* q = p18_pulse_create();
    void* hist = l170_pacing_hist_create();
    if (!q || !hist) {
        std::exit(2);
    }
    const uint64_t origin = now_ns() + 3000000ULL;
    std::thread source(produce_pulses, q, origin, cycles);
    RunState st{};
    st.seen.assign(cycles, 0);
    for (unsigned i = 0; i < cycles + 4; i++) {
        step_frame(q, hist, origin, jit, cycles, i, st);
    }
    source.join();
    Result out{};
    out.drops = p18_pulse_drops(q);
    out.late = st.late;
    out.pixels = st.pixels;
    out.mean_cpu = l170_u128_to_double_ms(st.total_cpu_ns) / static_cast<double>(cycles + 4);
    if (!l170_pacing_hist_summary(hist, &out.summary) || out.summary.sample_count == 0) {
        std::exit(4);
    }
    out.clock_rollbacks = st.cpu_rollbacks + out.summary.rollback_count;
    l170_pacing_hist_destroy(hist);
    p18_pulse_destroy(q);
    return out;
}

void print(const char* name, const Result& s, unsigned cycles) {
    const auto& h = s.summary;
    std::printf(
        "\"%s\":{\"observed\":%llu,\"input_count\":%u,\"p50_ms\":%.5f,\"p95_ms\":%.5f,"
        "\"p99_ms\":%.5f,\"p99_9_ms\":%.5f,\"max_ms\":%.5f,"
        "\"low_1pct_frame_ms\":%.5f,\"low_1pct_fps\":%.3f,"
        "\"low_0_1pct_frame_ms\":%.5f,\"low_0_1pct_fps\":%.3f,"
        "\"mean_paint_cpu_ms\":%.6f,\"deadline_overshoots_over_1ms\":%u,\"spsc_dropped\":%llu,"
        "\"marker_check\":%u,\"clock_rollbacks\":%llu,"
        "\"micro_stutter\":{\"stutter_over_16_7ms\":%llu,\"stutter_over_33_3ms\":%llu,"
        "\"stutter_over_50ms\":%llu,\"stutter_over_100ms\":%llu,\"hang_over_1000ms\":%llu,"
        "\"consecutive_delta_over_8ms\":%llu,\"consecutive_delta_over_16ms\":%llu}}",
        name, (unsigned long long)h.sample_count, cycles, h.p50_ms, h.p95_ms, h.p99_ms, h.p99_9_ms,
        h.max_ms, h.low_1pct_frame_ms, h.low_1pct_fps, h.low_0_1pct_frame_ms, h.low_0_1pct_fps,
        s.mean_cpu, s.late, (unsigned long long)s.drops, s.pixels,
        (unsigned long long)s.clock_rollbacks, (unsigned long long)h.stutter_over_16_7ms,
        (unsigned long long)h.stutter_over_33_3ms, (unsigned long long)h.stutter_over_50ms,
        (unsigned long long)h.stutter_over_100ms, (unsigned long long)h.hang_over_1000ms,
        (unsigned long long)h.consecutive_delta_over_8ms,
        (unsigned long long)h.consecutive_delta_over_16ms);
}

unsigned parse_cycles(int argc, char** argv) {
    unsigned cycles = kDefaultCycles;
    for (int i = 1; i + 1 < argc; i++) {
        if (std::strcmp(argv[i], "--cycles") != 0) {
            continue;
        }
        char* end = nullptr;
        const unsigned long val = std::strtoul(argv[i + 1], &end, 10);
        if (!end || *end != '\0' || val < kMinCycles || val > kMaxCycles) {
            std::fprintf(stderr, "invalid --cycles value (expected %u..%u)\n", kMinCycles,
                         kMaxCycles);
            std::exit(6);
        }
        cycles = static_cast<unsigned>(val);
    }
    return cycles;
}

}  // namespace

int main(int argc, char** argv) {
    const unsigned cycles = parse_cycles(argc, argv);
    const auto a = run(false, cycles);
    const auto b = run(true, cycles);
    const uint64_t total_rollbacks = a.clock_rollbacks + b.clock_rollbacks;
    std::printf("{");
    print("start_sample_two_surface_fifo", a, cycles);
    std::printf(",");
    print("jit_latest_one_surface", b, cycles);
    std::printf(
        ",\"physical_photons_measured\":false,\"period_ms\":8.333333,\"p50_difference_ms\":%.5f,"
        "\"clock_rollbacks\":%llu}\n",
        a.summary.p50_ms - b.summary.p50_ms, (unsigned long long)total_rollbacks);
    const bool ok = (a.summary.sample_count >= cycles - 2 && b.summary.sample_count >= cycles - 2 &&
                     !a.drops && !b.drops);
    return ok ? 0 : 5;
}
