// 【模块职责】定向验证入口有限幅值护栏对单样本极大有限尖峰的锁死防护、节拍恢复与异常计数准确性。
// 【上游入口与下游输出】直接实例化 Mixer（pass/source/music/impact）与 RoomBus，注入边界与异常尖峰并输出 JSON 核验摘要。
// 【线程模型与不变量】单线程离线回归，48 kHz 固定采样率；不依赖声卡或外部进程，适配 ASan+UBSan 构建。
// 【安全修改指南（供人类与轻量 AI 阅读）】保持与 l167_rt_guards.hpp 4.0 门槛一致；修改后须在 ASan+UBSan 下零错误通过。

#include <array>
#include <cfloat>
#include <cmath>
#include <cstdio>
#include <cstdlib>
#include <limits>
#include <vector>

#include "bus.hpp"
#include "p18_acoustic_bus.hpp"

namespace {

using zenith::audio::Control;
using zenith::audio::Kind;
using zenith::audio::Mixer;
using zenith::audio::Mode;
using zenith::audio::kMaxSafeInputAmplitude;
using zenith::audio::sanitize_input_sample;

void require(bool cond, const char* label) noexcept {
    if (!cond) {
        std::fprintf(stderr, "l167_spike_guard_test FAIL: %s\n", label);
        std::abort();
    }
}

void test_sanitize_helper() noexcept {
    bool abnormal = false;
    require(sanitize_input_sample(0.625, abnormal) == 0.625 && !abnormal, "normal passthrough");
    require(sanitize_input_sample(4.0, abnormal) == 4.0 && !abnormal, "+4.0 boundary");
    require(sanitize_input_sample(-4.0, abnormal) == -4.0 && !abnormal, "-4.0 boundary");

    abnormal = false;
    require(sanitize_input_sample(4.0001, abnormal) == kMaxSafeInputAmplitude && abnormal, "+over clamp");
    abnormal = false;
    require(sanitize_input_sample(-1e20, abnormal) == -kMaxSafeInputAmplitude && abnormal, "-over clamp");
    abnormal = false;
    require(sanitize_input_sample(std::numeric_limits<double>::quiet_NaN(), abnormal) == 0.0 && abnormal,
            "nan zero");
    abnormal = false;
    require(sanitize_input_sample(std::numeric_limits<double>::infinity(), abnormal) == 0.0 && abnormal,
            "+inf zero");
    abnormal = false;
    require(sanitize_input_sample(-std::numeric_limits<double>::infinity(), abnormal) == 0.0 && abnormal,
            "-inf zero");
}

void test_pass_and_valid_headroom() noexcept {
    constexpr unsigned kFrames = 64;
    std::array<float, 2 * kFrames> in{};
    std::array<float, 2 * kFrames> out{};
    in[0] = 0.625f;
    in[1] = -0.625f;
    in[2] = 3.5f;
    in[3] = -4.0f;

    Mixer pass_mixer(Mode::pass);
    pass_mixer.process(in.data(), out.data(), kFrames, 2, 2);
    require(out[0] == 0.625f && out[1] == -0.625f, "Mode::pass exact 0.625f passthrough");
    require(out[2] == 1.0f && out[3] == -1.0f, "Mode::pass clamp [-1, 1]");
    require(pass_mixer.read(3) == 0.0, "Mode::pass valid [-4, 4] invalid_count == 0");

    in[4] = 1e6f;
    in[5] = 0.0f;
    in[6] = FLT_MAX;
    in[7] = -FLT_MAX;
    pass_mixer.process(in.data(), out.data(), kFrames, 2, 2);
    require(out[4] == 1.0f && out[6] == 1.0f && out[7] == -1.0f, "Mode::pass spike output clamped");
    require(pass_mixer.read(3) == 2.0, "Mode::pass counts exactly 2 abnormal frames");

    Mixer music_mixer(Mode::music);
    in.fill(0.0f);
    in[0] = 4.0f;
    in[1] = -4.0f;
    music_mixer.process(in.data(), out.data(), kFrames, 2, 2);
    require(music_mixer.read(3) == 0.0, "Mode::music valid +-4.0 invalid_count == 0");
}

struct SpikeMetrics {
    unsigned lockup_samples{};
    float max_tail_after_frame1{};
    double invalid_count{};
};

SpikeMetrics measure_mixer_spike(Mode mode, float spike) {
    constexpr unsigned kFrames = 2048;
    const int channels = (mode == Mode::source) ? 1 : 2;
    std::vector<float> in(static_cast<std::size_t>(kFrames) * static_cast<std::size_t>(channels), 0.0f);
    std::vector<float> out(static_cast<std::size_t>(kFrames) * 2U, 0.0f);
    in[0] = spike;
    if (channels == 2) {
        in[1] = spike;
    }

    Mixer mixer(mode);
    if (mode == Mode::source) {
        Control scene{};
        scene.type = Kind::scene;
        require(mixer.head.configure(scene.spatial, {1.0, 0.0, 0.0}, 1.0, 0.0), "configure source scene");
        require(mixer.events.push(scene), "push source scene");
    }
    mixer.process(in.data(), out.data(), kFrames, channels, 2);

    SpikeMetrics metrics{};
    metrics.invalid_count = mixer.read(3);
    for (unsigned frame = 1; frame < kFrames; ++frame) {
        const float l = std::abs(out[frame * 2]);
        const float r = std::abs(out[frame * 2 + 1]);
        require(std::isfinite(l) && std::isfinite(r), "mixer output finite");
        const float peak = std::max(l, r);
        metrics.max_tail_after_frame1 = std::max(metrics.max_tail_after_frame1, peak);
        if (peak >= 0.429f) {
            ++metrics.lockup_samples;
        }
    }
    return metrics;
}

unsigned measure_roombus_spike(float spike) {
    constexpr unsigned kFrames = 2048;
    zenith::acoustic18::RoomBus room;
    require(room.geometry(nullptr, 0, nullptr, 0), "roombus geometry");
    require(room.scene({2.0, 0.0, 2.0}, {0.0, 0.0, 2.0}, 8, 0.2), "roombus scene");
    room.set_intensity(0.8);

    std::vector<float> buf(static_cast<std::size_t>(kFrames) * 2U, 0.0f);
    buf[0] = spike;
    buf[1] = spike;
    room.process(buf.data(), kFrames);

    unsigned lockup_samples = 0;
    for (unsigned frame = 3; frame < kFrames; ++frame) {
        const float l = std::abs(buf[frame * 2]);
        const float r = std::abs(buf[frame * 2 + 1]);
        require(std::isfinite(l) && std::isfinite(r), "roombus output finite");
        if (std::max(l, r) >= 0.99f) {
            ++lockup_samples;
        }
    }
    return lockup_samples;
}

unsigned test_beat_recovery_after_flt_max() {
    constexpr unsigned kBlock = 256;
    constexpr unsigned kMaxRecoverySamples = 24000;
    constexpr unsigned kPulseStart = 16000;
    constexpr unsigned kPulseLength = 512;

    Mixer mixer(Mode::music);
    Control accent{};
    accent.type = Kind::beat;
    require(mixer.events.push(accent), "push accent event");

    std::array<float, 2 * kBlock> in{};
    std::array<float, 2 * kBlock> out{};
    unsigned recovery_sample = 0;
    bool recovered = false;

    for (unsigned base = 0; base < kMaxRecoverySamples; base += kBlock) {
        in.fill(0.0f);
        for (unsigned i = 0; i < kBlock; ++i) {
            const unsigned sample_idx = base + i;
            if (sample_idx == 0) {
                in[2 * i] = FLT_MAX;
                in[2 * i + 1] = FLT_MAX;
            } else if (sample_idx >= kPulseStart && sample_idx < kPulseStart + kPulseLength) {
                const float val = 0.5f * std::sin(0.08f * static_cast<float>(sample_idx - kPulseStart));
                in[2 * i] = val;
                in[2 * i + 1] = val;
            }
        }
        mixer.process(in.data(), out.data(), kBlock, 2, 2);
        if (base >= kPulseStart && mixer.read(1) == 0.0 && !recovered) {
            recovery_sample = base + kBlock;
            recovered = true;
        }
    }

    require(mixer.read(3) == 1.0, "beat test invalid_count == 1");
    require(recovered && recovery_sample < kMaxRecoverySamples, "beat recovered within 0.5s");
    require(std::abs(mixer.read(0) - 120.0) > 1e-4, "beat onset updated bpm");
    return recovery_sample;
}

}  // namespace

int main() {
    test_sanitize_helper();
    test_pass_and_valid_headroom();

    const std::array<float, 4> spikes{1e6f, 1e20f, FLT_MAX, -FLT_MAX};
    const std::array<Mode, 3> modes{Mode::source, Mode::music, Mode::impact};

    unsigned total_mixer_lockup = 0;
    unsigned total_roombus_lockup = 0;
    float max_music_tail = 0.0f;

    for (float spike : spikes) {
        for (Mode mode : modes) {
            const auto metrics = measure_mixer_spike(mode, spike);
            require(metrics.invalid_count == 1.0, "mixer spike increments invalid_count by 1");
            require(metrics.lockup_samples == 0, "mixer lockup_samples == 0");
            total_mixer_lockup += metrics.lockup_samples;
            if (mode == Mode::music) {
                max_music_tail = std::max(max_music_tail, metrics.max_tail_after_frame1);
                require(metrics.max_tail_after_frame1 <= 0.003f, "music DcBlocker residual <= 0.0028");
            }
        }
        const unsigned room_lockup = measure_roombus_spike(spike);
        require(room_lockup == 0, "roombus lockup_samples == 0");
        total_roombus_lockup += room_lockup;
    }

    const unsigned beat_recovery_samples = test_beat_recovery_after_flt_max();
    std::printf(
        "{\"mixer_lockup_samples\":%u,\"roombus_lockup_samples\":%u,"
        "\"max_music_dc_tail\":%.6f,\"beat_recovery_samples\":%u,\"status\":\"ok\"}\n",
        total_mixer_lockup, total_roombus_lockup, max_music_tail, beat_recovery_samples);
    return 0;
}
