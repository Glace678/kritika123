// 【模块职责】离线审计实时音频静音衰减耗时倍数、非正规浮点样本计数与回调前后浮点控制字逐比特还原。
// 【上下游】直接实例化 RoomBus、Mixer、Music::Filter、Beat 与 Biquad，输出单行 JSON 并以退出码校验门槛。
// 【线程模型与不变量】单线程离线基准，固定 48 kHz 与 1024 帧块；仅测本机算法路径，不访问声卡或游戏进程。
// 【修改指南】以 -O3 -ffp-contract=off -fno-builtin 编译运行；同时验证软件冲零与 RAII FTZ/DAZ 守卫。

#include <algorithm>
#include <array>
#include <chrono>
#include <cmath>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <vector>

#include "bus.hpp"
#include "p18_acoustic_bus.hpp"

namespace {

using Clock = std::chrono::steady_clock;

void require(bool cond, const char* label) noexcept {
    if (!cond) {
        std::fprintf(stderr, "FAIL: %s\n", label);
        std::abort();
    }
}

std::uint32_t read_mxcsr() noexcept {
#if defined(__x86_64__) || defined(_M_X64) || defined(__SSE2__) || defined(__SSE__) || \
    (defined(_M_IX86_FP) && _M_IX86_FP >= 1)
    return _mm_getcsr();
#else
    return 0U;
#endif
}

std::int64_t median_ns(std::vector<std::int64_t> values) {
    std::sort(values.begin(), values.end());
    return values[values.size() / 2];
}

struct RoomBench {
    std::int64_t active_ns{};
    std::int64_t silent_ns{};
    double ratio{};
};

RoomBench bench_room_bus() {
    constexpr unsigned kFrames = 1024;
    constexpr unsigned kActiveBlocks = 128;
    constexpr unsigned kSilentBlocks = 800;
    zenith::acoustic18::RoomBus room;
    require(room.geometry(nullptr, 0, nullptr, 0), "room geometry");
    require(room.scene({2.0, 0.0, 2.0}, {0.0, 0.0, 2.0}, 8, 0.2), "room scene");
    room.intensity = 0.8;

    std::array<float, 2 * kFrames> buf{};
    std::vector<std::int64_t> active_times;
    std::vector<std::int64_t> silent_tail_times;
    active_times.reserve(kActiveBlocks);
    silent_tail_times.reserve(400);

    for (unsigned b = 0; b < kActiveBlocks; ++b) {
        for (unsigned i = 0; i < kFrames; ++i) {
            const float s = static_cast<float>(0.25 * std::sin(0.07 * (b * kFrames + i)));
            buf[2 * i] = s;
            buf[2 * i + 1] = -0.7f * s;
        }
        const auto t0 = Clock::now();
        room.process(buf.data(), kFrames);
        const auto dt = std::chrono::duration_cast<std::chrono::nanoseconds>(Clock::now() - t0).count();
        active_times.push_back(dt);
    }

    for (unsigned b = 0; b < kSilentBlocks; ++b) {
        buf.fill(0.0f);
        const auto t0 = Clock::now();
        room.process(buf.data(), kFrames);
        const auto dt = std::chrono::duration_cast<std::chrono::nanoseconds>(Clock::now() - t0).count();
        if (b >= 400) {
            silent_tail_times.push_back(dt);
        }
    }

    RoomBench out{};
    out.active_ns = median_ns(active_times);
    out.silent_ns = median_ns(silent_tail_times);
    out.ratio = out.active_ns > 0 ? static_cast<double>(out.silent_ns) / static_cast<double>(out.active_ns) : 0.0;
    return out;
}

struct SubnormalAudit {
    std::size_t filter_subnormals{};
    std::size_t beat_subnormals{};
    std::size_t biquad_subnormals{};
};

SubnormalAudit audit_subnormals() noexcept {
    constexpr unsigned kSilentSamples = 400000;
    SubnormalAudit audit{};

    zenith::audio::Filter svf{};
    const double gain = std::tan(zenith::audio::pi * 340.0 / zenith::audio::sample_rate);
    const double norm = 1.0 / (1.0 + gain * (gain + std::sqrt(2.0)));
    for (unsigned i = 0; i < 4096; ++i) {
        (void)svf.run(0.3 * std::sin(0.05 * i), gain, norm);
    }
    for (unsigned i = 0; i < kSilentSamples; ++i) {
        const double y = svf.run(0.0, gain, norm);
        if (std::fpclassify(y) == FP_SUBNORMAL || std::fpclassify(svf.first) == FP_SUBNORMAL ||
            std::fpclassify(svf.second) == FP_SUBNORMAL) {
            ++audit.filter_subnormals;
        }
    }

    zenith::audio::Beat beat{};
    for (unsigned i = 0; i < 2048; ++i) {
        (void)beat.update({0.5, 0.5});
    }
    for (unsigned i = 0; i < kSilentSamples; ++i) {
        (void)beat.update({0.0, 0.0});
        if (std::fpclassify(beat.bpm()) == FP_SUBNORMAL) {
            ++audit.beat_subnormals;
        }
    }

    zenith::acoustic18::Biquad bq{};
    bq.set(250.0, 0.7071067811865475, false);
    for (unsigned i = 0; i < 4096; ++i) {
        (void)bq.run(0.3 * std::sin(0.05 * i));
    }
    for (unsigned i = 0; i < kSilentSamples; ++i) {
        const double y = bq.run(0.0);
        if (std::fpclassify(y) == FP_SUBNORMAL || std::fpclassify(bq.h1) == FP_SUBNORMAL ||
            std::fpclassify(bq.h2) == FP_SUBNORMAL) {
            ++audit.biquad_subnormals;
        }
    }
    return audit;
}

bool verify_mxcsr_preservation() noexcept {
    constexpr unsigned kFrames = 1024;
    std::array<float, 2 * kFrames> in{};
    std::array<float, 2 * kFrames> out{};
    in.fill(0.05f);

    const std::uint32_t before_mixer = read_mxcsr();
    zenith::audio::Mixer mixer(zenith::audio::Mode::music);
    mixer.process(in.data(), out.data(), kFrames, 2, 2);
    const std::uint32_t after_mixer = read_mxcsr();

    zenith::acoustic18::RoomBus room;
    room.geometry(nullptr, 0, nullptr, 0);
    room.scene({2.0, 0.0, 2.0}, {0.0, 0.0, 2.0}, 8, 0.2);
    const std::uint32_t before_room = read_mxcsr();
    room.process(out.data(), kFrames);
    const std::uint32_t after_room = read_mxcsr();

    return before_mixer == after_mixer && before_room == after_room;
}

}  // namespace

int main() {
    const auto bench = bench_room_bus();
    const auto audit = audit_subnormals();
    const bool mxcsr_ok = verify_mxcsr_preservation();

    std::printf(
        "{\"room_active_median_ns\":%lld,\"room_silent_400_799_median_ns\":%lld,"
        "\"room_silent_ratio\":%.4f,\"filter_subnormals\":%zu,\"beat_subnormals\":%zu,"
        "\"biquad_subnormals\":%zu,\"mxcsr_preserved\":%s}\n",
        static_cast<long long>(bench.active_ns), static_cast<long long>(bench.silent_ns),
        bench.ratio, audit.filter_subnormals, audit.beat_subnormals, audit.biquad_subnormals,
        mxcsr_ok ? "true" : "false");

    require(bench.ratio <= 1.5, "room_silent_ratio <= 1.5");
    require(audit.filter_subnormals == 0, "filter_subnormals == 0");
    require(audit.beat_subnormals == 0, "beat_subnormals == 0");
    require(audit.biquad_subnormals == 0, "biquad_subnormals == 0");
    require(mxcsr_ok, "mxcsr_preserved");
    return 0;
}
