// 【模块职责】定向回归验证 RoomBus 复用 BS.1770-4 软限幅的真峰值上限、无硬削波与早反射延迟保持/静音重入对齐。
// 【上下游】链接 callback.cpp 的 C ABI 与直接实例化 RoomBus，覆盖近墙方波、正弦波、15 m 墙面切出与 2 m 墙面静音重入。
// 【线程模型与不变量】在 ASan+UBSan 与 TSan 下均应零告警通过；按单所有者逐块调用契约执行确定性断言。
// 【修改指南】以 -std=c++20 -O3 -ffp-contract=off -fno-builtin 编译，分别配 -fsanitize=address,undefined 与 -fsanitize=thread 运行。

#include <algorithm>
#include <array>
#include <cmath>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <vector>

#include "p18_acoustic_bus.hpp"

extern "C" int kz_start(unsigned, unsigned) noexcept;
extern "C" int kz_pcm(const float*, float*, unsigned, int) noexcept;
extern "C" void kz_stop() noexcept;
extern "C" int kz_p18_mesh(const double*, unsigned, const std::uint32_t*, unsigned) noexcept;
extern "C" int kz_p18_scene(const double*, const double*, double, unsigned, double) noexcept;
extern "C" int kz_p18_read(double*, unsigned) noexcept;

namespace {

constexpr double kSampleRate = 48000.0;
constexpr double kTwoPi = 6.28318530717958647692;
constexpr float kCeiling = 0.430001f;

void require(bool cond, const char* label) noexcept {
    if (!cond) {
        std::fprintf(stderr, "FAIL: %s\n", label);
        std::abort();
    }
}

struct WallMesh {
    std::array<double, 12> verts{};
    std::array<std::uint32_t, 10> faces{0, 1, 2, 0, 2, 0, 2, 3, 0, 2};
};

WallMesh make_wall(double wall_y, double span = 25.0) noexcept {
    WallMesh wall{};
    wall.verts = {
        -span, wall_y, -span,
         span, wall_y, -span,
         span, wall_y,  span,
        -span, wall_y,  span,
    };
    return wall;
}

struct PeakStats {
    float peak{};
    std::size_t over_043{};
    std::size_t hard_clip{};
};

PeakStats run_c_abi_ceiling(double wall_y, double freq_hz, bool square_wave) {
    const auto wall = make_wall(wall_y);
    const double src[3]{2.0, 0.0, 2.0};
    const double ear[3]{0.0, 0.0, 2.0};
    require(kz_start(1, 48000) == 1, "kz_start");
    require(kz_p18_mesh(wall.verts.data(), 4, wall.faces.data(), 2) == 1, "kz_p18_mesh");
    require(kz_p18_scene(src, ear, 0.0, 8, 0.2) == 1, "kz_p18_scene");

    double state[22]{};
    require(kz_p18_read(state, 22) == 1, "kz_p18_read");
    require(state[7] > state[0] && state[8] > 0.0, "c_abi wall reflection active");

    std::array<float, 1024> in{};
    std::array<float, 2048> out{};
    PeakStats stats{};
    for (unsigned blk = 0; blk < 32; ++blk) {
        for (unsigned i = 0; i < 1024; ++i) {
            const double phase = kTwoPi * freq_hz * static_cast<double>(blk * 1024 + i) / kSampleRate;
            const double s = std::sin(phase);
            if (square_wave) {
                in[i] = s >= 0.0 ? 0.95f : -0.95f;
            } else {
                in[i] = static_cast<float>(0.95 * s);
            }
        }
        require(kz_pcm(in.data(), out.data(), 1024, 1) == 1, "kz_pcm");
        for (float x : out) {
            require(std::isfinite(x), "c_abi sample finite");
            const float ax = std::abs(x);
            stats.peak = std::max(stats.peak, ax);
            if (ax > 0.43f) {
                ++stats.over_043;
            }
            if (ax >= 0.99999f) {
                ++stats.hard_clip;
            }
        }
    }
    kz_stop();
    return stats;
}

PeakStats run_direct_roombus_ceiling() {
    const auto wall = make_wall(0.5);
    zenith::acoustic18::RoomBus room;
    require(room.geometry(wall.verts.data(), 4, wall.faces.data(), 2), "direct room geometry");
    require(room.scene({2.0, 0.0, 2.0}, {0.0, 0.0, 2.0}, 8, 0.2), "direct room scene");
    require(room.current_result().echo.gain > 0.0, "direct room echo active");

    std::array<float, 2048> stereo{};
    PeakStats stats{};
    for (unsigned blk = 0; blk < 16; ++blk) {
        for (unsigned i = 0; i < 1024; ++i) {
            const double phase = kTwoPi * 1000.0 * static_cast<double>(blk * 1024 + i) / kSampleRate;
            const float s = static_cast<float>(0.95 * std::sin(phase));
            stereo[2 * i] = s;
            stereo[2 * i + 1] = s;
        }
        room.process(stereo.data(), 1024);
        for (float x : stereo) {
            require(std::isfinite(x), "direct sample finite");
            const float ax = std::abs(x);
            stats.peak = std::max(stats.peak, ax);
            if (ax > 0.43f) {
                ++stats.over_043;
            }
            if (ax >= 0.99999f) {
                ++stats.hard_clip;
            }
        }
    }
    return stats;
}

struct PitchStats {
    double freq_hz{};
    double max_delay_rate{};
    std::size_t crossings{};
};

PitchStats measure_pitch(const std::vector<float>& signal, std::size_t start, std::size_t end,
                         double expected_hz) noexcept {
    std::vector<double> zeros;
    for (std::size_t i = start + 1; i < end; ++i) {
        if (signal[i - 1] <= 0.0f && signal[i] > 0.0f) {
            const double denom = static_cast<double>(signal[i]) - static_cast<double>(signal[i - 1]);
            const double frac = denom > 0.0 ? (-static_cast<double>(signal[i - 1]) / denom) : 0.0;
            zeros.push_back(static_cast<double>(i - 1) + frac);
        }
    }
    PitchStats out{};
    out.crossings = zeros.size();
    if (zeros.size() < 3) {
        return out;
    }
    const double span = zeros.back() - zeros.front();
    out.freq_hz = static_cast<double>(zeros.size() - 1) * kSampleRate / span;
    const double expected_period = kSampleRate / expected_hz;
    for (std::size_t k = 1; k < zeros.size(); ++k) {
        const double period = zeros[k] - zeros[k - 1];
        const double rate = std::abs(period - expected_period) / expected_period;
        out.max_delay_rate = std::max(out.max_delay_rate, rate);
    }
    return out;
}

zenith::acoustic18::Result make_wall_result(double wall_y) {
    const auto wall = make_wall(wall_y);
    zenith::acoustic18::RoomBus tmp;
    require(tmp.geometry(wall.verts.data(), 4, wall.faces.data(), 2), "tmp wall geometry");
    zenith::acoustic18::Result res{};
    require(tmp.solve_scene({2.0, 0.0, 2.0}, {0.0, 0.0, 2.0}, 8, 0.2, res), "tmp wall solve");
    return res;
}

PitchStats run_echo_disappear_test() {
    const auto res15 = make_wall_result(15.0);
    auto dry_res = res15;
    dry_res.echo = {};

    zenith::acoustic18::RoomBus room;
    zenith::acoustic18::RoomBus dry;
    require(room.geometry(nullptr, 0, nullptr, 0), "wall15 geometry");
    require(dry.geometry(nullptr, 0, nullptr, 0), "wall15 dry geometry");
    room.publish_result(res15);
    dry.publish_result(dry_res);
    require(res15.echo.meters > 25.0 && res15.echo.gain > 0.0, "wall15 echo active");

    std::array<float, 2048> buf_room{};
    std::array<float, 2048> buf_dry{};
    for (unsigned blk = 0; blk < 24; ++blk) {
        for (unsigned i = 0; i < 1024; ++i) {
            const double phase = kTwoPi * 440.0 * static_cast<double>(blk * 1024 + i) / kSampleRate;
            const float s = static_cast<float>(0.15 * std::sin(phase));
            buf_room[2 * i] = s;
            buf_room[2 * i + 1] = s;
            buf_dry[2 * i] = s;
            buf_dry[2 * i + 1] = s;
        }
        room.process(buf_room.data(), 1024);
        dry.process(buf_dry.data(), 1024);
    }

    room.publish_result(dry_res);
    std::vector<float> tail;
    tail.reserve(4096);
    for (unsigned blk = 0; blk < 4; ++blk) {
        buf_room.fill(0.0f);
        buf_dry.fill(0.0f);
        room.process(buf_room.data(), 1024);
        dry.process(buf_dry.data(), 1024);
        for (unsigned i = 0; i < 1024; ++i) {
            tail.push_back(buf_room[2 * i] - buf_dry[2 * i]);
        }
    }
    return measure_pitch(tail, 128, 3600, 440.0);
}

struct ReentryStats {
    unsigned measured_delay{};
    unsigned expected_delay{};
    double fadein_freq_hz{};
};

void warmup_and_fade_to_silence(zenith::acoustic18::RoomBus& room,
                                const zenith::acoustic18::Result& res15) {
    room.publish_result(res15);
    std::array<float, 2048> stereo{};
    for (unsigned blk = 0; blk < 16; ++blk) {
        for (unsigned i = 0; i < 1024; ++i) {
            const float s = static_cast<float>(0.15 * std::sin(kTwoPi * 440.0 * i / kSampleRate));
            stereo[2 * i] = s;
            stereo[2 * i + 1] = s;
        }
        room.process(stereo.data(), 1024);
    }
    auto no_echo = res15;
    no_echo.echo = {};
    room.publish_result(no_echo);
    for (unsigned blk = 0; blk < 16; ++blk) {
        stereo.fill(0.0f);
        room.process(stereo.data(), 1024);
    }
}

unsigned measure_reentry_impulse_delay(zenith::acoustic18::RoomBus& room,
                                       zenith::acoustic18::RoomBus& dry) {
    std::array<float, 2048> buf_room{};
    std::array<float, 2048> buf_dry{};
    buf_room[0] = 0.20f;
    buf_room[1] = 0.20f;
    buf_dry[0] = 0.20f;
    buf_dry[1] = 0.20f;
    room.process(buf_room.data(), 1024);
    dry.process(buf_dry.data(), 1024);

    unsigned best_idx = 0;
    float best_val = 0.0f;
    for (unsigned i = 1; i < 1024; ++i) {
        const float diff = std::abs(buf_room[2 * i] - buf_dry[2 * i]);
        if (diff > best_val) {
            best_val = diff;
            best_idx = i;
        }
    }
    require(best_val > 1e-5f, "reentry impulse echo present on first block");
    return best_idx;
}

double measure_reentry_fadein_hz(zenith::acoustic18::RoomBus& room,
                                 zenith::acoustic18::RoomBus& dry) {
    std::array<float, 2048> buf_room{};
    std::array<float, 2048> buf_dry{};
    std::vector<float> fadein_ref;
    fadein_ref.reserve(4096);
    for (unsigned blk = 0; blk < 4; ++blk) {
        for (unsigned i = 0; i < 1024; ++i) {
            const double phase = kTwoPi * 440.0 * static_cast<double>(blk * 1024 + i) / kSampleRate;
            const float s = static_cast<float>(0.12 * std::sin(phase));
            buf_room[2 * i] = s;
            buf_room[2 * i + 1] = s;
            buf_dry[2 * i] = s;
            buf_dry[2 * i + 1] = s;
        }
        room.process(buf_room.data(), 1024);
        dry.process(buf_dry.data(), 1024);
        for (unsigned i = 0; i < 1024; ++i) {
            fadein_ref.push_back(buf_room[2 * i] - buf_dry[2 * i]);
        }
    }
    return measure_pitch(fadein_ref, 512, 4096, 440.0).freq_hz;
}

ReentryStats run_silent_reentry_test() {
    const auto res15 = make_wall_result(15.0);
    const auto res2 = make_wall_result(2.0);
    auto dry_res = res2;
    dry_res.echo = {};

    zenith::acoustic18::RoomBus room;
    zenith::acoustic18::RoomBus dry;
    require(room.geometry(nullptr, 0, nullptr, 0), "reentry room geometry");
    require(dry.geometry(nullptr, 0, nullptr, 0), "reentry dry geometry");
    warmup_and_fade_to_silence(room, res15);
    warmup_and_fade_to_silence(dry, dry_res);

    room.publish_result(res2);
    dry.publish_result(dry_res);
    const unsigned best_idx = measure_reentry_impulse_delay(room, dry);
    const double fadein_hz = measure_reentry_fadein_hz(room, dry);
    const double raw_delay =
        (res2.echo.meters - res2.direct) * kSampleRate / zenith::acoustic18::sound_speed;
    return {best_idx, static_cast<unsigned>(std::lround(raw_delay)), fadein_hz};
}

}  // namespace

int main() {
    const auto sq_05 = run_c_abi_ceiling(0.5, 500.0, true);
    const auto sin_50 = run_c_abi_ceiling(5.0, 1000.0, false);
    const auto direct = run_direct_roombus_ceiling();
    const auto tail = run_echo_disappear_test();
    const auto reentry = run_silent_reentry_test();

    std::printf(
        "{\"sq_05_peak\":%.6f,\"sq_05_over_043\":%zu,\"sin_50_peak\":%.6f,"
        "\"direct_peak\":%.6f,\"direct_hard_clip\":%zu,\"tail_freq_hz\":%.3f,"
        "\"tail_max_delay_rate\":%.6f,\"reentry_delay\":%u,\"reentry_expected\":%u,"
        "\"reentry_fadein_hz\":%.3f}\n",
        sq_05.peak, sq_05.over_043, sin_50.peak, direct.peak, direct.hard_clip, tail.freq_hz,
        tail.max_delay_rate, reentry.measured_delay, reentry.expected_delay,
        reentry.fadein_freq_hz);
    std::fflush(stdout);

    require(sq_05.peak <= kCeiling && sq_05.over_043 == 0, "y=0.5m 500Hz square <= 0.43");
    require(sin_50.peak <= kCeiling && sin_50.over_043 == 0, "y=5m 1kHz sine <= 0.43");
    require(direct.peak <= kCeiling && direct.hard_clip == 0, "direct 0.95f sine <= 0.43 no clip");
    require(tail.crossings >= 20, "tail zero crossings sufficient");
    require(tail.freq_hz >= 435.0 && tail.freq_hz <= 445.0, "tail freq in 440Hz +- 5Hz");
    require(tail.max_delay_rate < 0.01, "tail delay frozen");
    require(std::abs(static_cast<int>(reentry.measured_delay) -
                     static_cast<int>(reentry.expected_delay)) <= 2,
            "reentry first-frame delay snapped");
    require(reentry.fadein_freq_hz >= 435.0 && reentry.fadein_freq_hz <= 445.0,
            "reentry fade-in freq in 440Hz +- 5Hz");
    return 0;
}
