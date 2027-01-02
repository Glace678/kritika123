// 【模块职责】定向回归验证 Mixer 欠载状态机、跨块线性淡出与起点感知交叉淡化，覆盖过零点、单帧欠载、异常声道与冷启动透传。
// 【上游入口与下游输出】直接包含 zenith/audio/bus.hpp 并以单线程离线驱动 Mixer::process，输出单行 JSON 汇总并通过退出码断言门槛。
// 【线程模型与不变量】48 kHz 单线程离线测试，支持 ASan+UBSan 与 --wrap 分配拦截构建，确认全过程实时回调零堆分配。
// 【安全修改指南（供人类与轻量 AI 阅读）】勿放宽相邻样本阶跃阈值或冷启动精确透传断言；新增边界用例需同步在 ASan+UBSan 下复测。

#include <algorithm>
#include <array>
#include <atomic>
#include <cmath>
#include <cstddef>
#include <cstdio>
#include <cstdlib>

#include "bus.hpp"

namespace {

constexpr unsigned kFadeSamples = 96;
constexpr unsigned kBlockFrames = 128;

std::atomic<std::size_t> g_active_allocs{0};
bool g_track_allocs = false;

void check(bool condition, const char* label) noexcept {
    if (!condition) {
        std::fprintf(stderr, "l167_mixer_declick_test FAIL: %s\n", label);
        std::abort();
    }
}

bool near_eq(float actual, float expected, float eps = 1e-5f) noexcept {
    return std::isfinite(actual) && std::abs(actual - expected) <= eps;
}

#if defined(L167_WRAP_ALLOC)
extern "C" void* __real_malloc(std::size_t);
extern "C" void* __real_calloc(std::size_t, std::size_t);
extern "C" void* __real_realloc(void*, std::size_t);
extern "C" void* __real__Znwm(std::size_t);
extern "C" void* __real__Znam(std::size_t);

std::atomic<std::size_t> g_total_allocs{0};

void note_alloc() noexcept {
    g_total_allocs.fetch_add(1, std::memory_order_relaxed);
    if (g_track_allocs) {
        g_active_allocs.fetch_add(1, std::memory_order_relaxed);
    }
}

extern "C" void* __wrap_malloc(std::size_t bytes) {
    note_alloc();
    return __real_malloc(bytes);
}

extern "C" void* __wrap_calloc(std::size_t count, std::size_t bytes) {
    note_alloc();
    return __real_calloc(count, bytes);
}

extern "C" void* __wrap_realloc(void* ptr, std::size_t bytes) {
    note_alloc();
    return __real_realloc(ptr, bytes);
}

extern "C" void* __wrap__Znwm(std::size_t bytes) {
    note_alloc();
    return __real__Znwm(bytes);
}

extern "C" void* __wrap__Znam(std::size_t bytes) {
    note_alloc();
    return __real__Znam(bytes);
}
#endif

float max_adjacent_diff(const float* stereo, unsigned frames, float prev_left, float prev_right) noexcept {
    float max_diff = 0.0f;
    float cur_left = prev_left;
    float cur_right = prev_right;
    for (unsigned pos = 0; pos < frames; ++pos) {
        const float next_left = stereo[pos * 2];
        const float next_right = stereo[pos * 2 + 1];
        check(std::isfinite(next_left) && std::isfinite(next_right), "non-finite sample");
        max_diff = std::max(max_diff, std::abs(next_left - cur_left));
        max_diff = std::max(max_diff, std::abs(next_right - cur_right));
        cur_left = next_left;
        cur_right = next_right;
    }
    return max_diff;
}

void test_zero_crossing_underrun_recovery() noexcept {
    zenith::audio::Mixer mixer(zenith::audio::Mode::pass);
    std::array<float, 2 * kBlockFrames> in{};
    std::array<float, 2 * kBlockFrames> out{};

    in.fill(0.5f);
    in[(kBlockFrames - 1) * 2] = 0.0f;
    in[(kBlockFrames - 1) * 2 + 1] = 0.0f;
    mixer.process(in.data(), out.data(), kBlockFrames, 2, 2);
    check(near_eq(out[(kBlockFrames - 1) * 2], 0.0f), "zero-crossing tail left");

    out.fill(1.0f);
    mixer.process(nullptr, out.data(), kBlockFrames, 2, 2);
    for (float s : out) {
        check(s == 0.0f, "zero-crossing underrun silence");
    }

    in.fill(0.5f);
    mixer.process(in.data(), out.data(), kBlockFrames, 2, 2);
    const float expected_first = 0.5f / static_cast<float>(kFadeSamples);
    check(near_eq(out[0], expected_first), "zero-crossing recovery first left");
    check(near_eq(out[1], expected_first), "zero-crossing recovery first right");
    check(max_adjacent_diff(out.data(), kBlockFrames, 0.0f, 0.0f) <= 0.01f, "zero-crossing max step");
    check(near_eq(out[(kFadeSamples - 1) * 2], 0.5f), "zero-crossing recovery settled");
    check(mixer.read(3) == 1.0, "zero-crossing invalid count");
}

void test_single_frame_underrun_and_crossfade() noexcept {
    zenith::audio::Mixer mixer(zenith::audio::Mode::pass);
    std::array<float, 2 * kBlockFrames> in{};
    std::array<float, 2 * kBlockFrames> out{};

    in.fill(0.5f);
    mixer.process(in.data(), out.data(), kBlockFrames, 2, 2);

    std::array<float, 2> one_frame{};
    mixer.process(nullptr, one_frame.data(), 1, 2, 2);
    const float expected_step1 = 0.5f * static_cast<float>(kFadeSamples - 1) / static_cast<float>(kFadeSamples);
    check(near_eq(one_frame[0], expected_step1), "1-frame underrun left 95/96");
    check(near_eq(one_frame[1], expected_step1), "1-frame underrun right 95/96");

    in.fill(-0.5f);
    mixer.process(in.data(), out.data(), kBlockFrames, 2, 2);
    const float gain1 = 1.0f / static_cast<float>(kFadeSamples);
    const float expected_xfade0 = expected_step1 * (1.0f - gain1) + (-0.5f) * gain1;
    check(near_eq(out[0], expected_xfade0), "1-frame recovery crossfade first left");
    check(near_eq(out[1], expected_xfade0), "1-frame recovery crossfade first right");
    const float max_step = max_adjacent_diff(out.data(), kBlockFrames, one_frame[0], one_frame[1]);
    check(max_step <= 0.012f, "1-frame recovery crossfade max step");
    check(near_eq(out[(kFadeSamples - 1) * 2], -0.5f), "1-frame recovery crossfade settled");
}

void test_consecutive_single_frame_underruns() noexcept {
    zenith::audio::Mixer mixer(zenith::audio::Mode::pass);
    std::array<float, 2 * kBlockFrames> in{};
    std::array<float, 2 * kBlockFrames> out{};
    in.fill(0.5f);
    mixer.process(in.data(), out.data(), kBlockFrames, 2, 2);

    float prev_l = 0.5f;
    float prev_r = 0.5f;
    for (unsigned step = 0; step < kFadeSamples; ++step) {
        std::array<float, 2> one{};
        mixer.process(nullptr, one.data(), 1, 2, 2);
        const float expected = 0.5f * static_cast<float>(kFadeSamples - 1 - step) /
                               static_cast<float>(kFadeSamples);
        check(near_eq(one[0], expected), "consecutive 1-frame left step");
        check(near_eq(one[1], expected), "consecutive 1-frame right step");
        check(std::abs(one[0] - prev_l) <= 0.006f, "consecutive 1-frame left diff");
        check(std::abs(one[1] - prev_r) <= 0.006f, "consecutive 1-frame right diff");
        prev_l = one[0];
        prev_r = one[1];
    }
    check(near_eq(prev_l, 0.0f) && near_eq(prev_r, 0.0f), "consecutive 1-frame reached zero");

    // 交叉淡化中途再次欠载应从当前输出平滑淡出且保持有界。
    in.fill(0.5f);
    mixer.process(in.data(), out.data(), 10, 2, 2);
    const float mid_l = out[9 * 2];
    std::array<float, 2> re_underrun{};
    mixer.process(nullptr, re_underrun.data(), 1, 2, 2);
    const float expected_re = mid_l * static_cast<float>(kFadeSamples - 1) / static_cast<float>(kFadeSamples);
    check(near_eq(re_underrun[0], expected_re), "mid-fade-in re-underrun left");
}

void test_invalid_target_recovery() noexcept {
    zenith::audio::Mixer mixer(zenith::audio::Mode::pass);
    std::array<float, 2 * kBlockFrames> in{};
    std::array<float, 2 * kBlockFrames> out{};
    in.fill(0.5f);
    mixer.process(in.data(), out.data(), kBlockFrames, 2, 2);

    std::array<float, 4 * kBlockFrames> bad_out{};
    bad_out.fill(0.75f);
    mixer.process(in.data(), bad_out.data(), kBlockFrames, 2, 4);
    for (float s : bad_out) {
        check(s == 0.0f, "target!=2 output must be zeroed");
    }

    in.fill(-0.5f);
    mixer.process(in.data(), out.data(), kBlockFrames, 2, 2);
    const float expected_first = -0.5f / static_cast<float>(kFadeSamples);
    check(near_eq(out[0], expected_first), "target!=2 recovery first left");
    check(near_eq(out[1], expected_first), "target!=2 recovery first right");
    check(max_adjacent_diff(out.data(), kBlockFrames, 0.0f, 0.0f) <= 0.01f, "target!=2 recovery max step");
    check(near_eq(out[(kFadeSamples - 1) * 2], -0.5f), "target!=2 recovery settled");
}

void test_cold_start_exact_passthrough() noexcept {
    zenith::audio::Mixer mixer(zenith::audio::Mode::pass);
    std::array<float, 2 * kBlockFrames> in{};
    std::array<float, 2 * kBlockFrames> out{};
    in[1] = 0.625f;
    out.fill(1.0f);

    // 连续多次冷启动非法调用（含非法输入通道与 target!=2）不得触发首块淡入。
    mixer.process(in.data(), out.data(), kBlockFrames, 1, 2);
    check(out == std::array<float, 2 * kBlockFrames>{}, "cold start invalid channels silence");
    std::array<float, 4 * kBlockFrames> quad{};
    quad.fill(1.0f);
    mixer.process(in.data(), quad.data(), kBlockFrames, 2, 4);
    check(quad == std::array<float, 4 * kBlockFrames>{}, "cold start invalid target silence");
    check(mixer.read(3) == 2.0, "cold start invalid count");

    mixer.process(in.data(), out.data(), kBlockFrames, 2, 2);
    check(out == in, "cold start Mode::pass bit-exact passthrough");
    check(out[1] == 0.625f, "cold start 0.625f bit-exact");
}

}  // namespace

int main() {
#if defined(L167_WRAP_ALLOC)
    void* probe = std::malloc(16);
    check(probe != nullptr && g_total_allocs.load(std::memory_order_relaxed) > 0, "wrap_malloc self-check");
    std::free(probe);
#endif
    g_track_allocs = true;
    test_zero_crossing_underrun_recovery();
    test_single_frame_underrun_and_crossfade();
    test_consecutive_single_frame_underruns();
    test_invalid_target_recovery();
    test_cold_start_exact_passthrough();
    g_track_allocs = false;

    const std::size_t allocs = g_active_allocs.load(std::memory_order_relaxed);
    check(allocs == 0, "non-zero heap allocation during mixer tests");
    std::printf("{\"tests\":5,\"allocations\":%zu,\"status\":\"ok\"}\n", allocs);
    return 0;
}
