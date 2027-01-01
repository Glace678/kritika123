// 【模块职责】离线核验 Binaural 4 ms 双路交叉淡化消爆音、高频连跳连续性、冷启动瞬时定位与百万帧零分配。
// 【上游入口与下游输出】链接 callback.cpp 导出符号，驱动 440 Hz 连续正弦单声道流并输出单行 JSON 指标摘要。
// 【线程模型与不变量】48 kHz 单声道源模式；支持 --wrap 分配拦截与 ASan/UBSan/TSan 编译，回调期间零堆分配。
// 【安全修改指南（供人类与轻量 AI 阅读）】保持相邻样本最大阶跃 < 0.02 门禁，变更交叉淡化算法后须全量重跑。

#include <algorithm>
#include <array>
#include <atomic>
#include <cmath>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <numbers>

namespace {

extern "C" {
int kz_start(unsigned, unsigned) noexcept;
void kz_stop() noexcept;
int kz_scene(double, double, double, double, double) noexcept;
int kz_pcm(const float*, float*, unsigned, int) noexcept;
double kz_read(unsigned) noexcept;
}

constexpr unsigned kSampleRate = 48000;
constexpr double kStepGate = 0.02;
constexpr double kSineFreq = 440.0;
constexpr double kSineAmp = 0.25;

std::atomic<std::size_t> g_callback_allocs{0};
thread_local bool g_in_audio_callback = false;

void require(bool cond, const char* label) noexcept {
    if (!cond) {
        std::fprintf(stderr, "l167_binaural_declick_probe FAIL: %s\n", label);
        std::abort();
    }
}

#if defined(L167_WRAP_ALLOC)
extern "C" void* __real_malloc(std::size_t);
extern "C" void* __real_calloc(std::size_t, std::size_t);
extern "C" void* __real_realloc(void*, std::size_t);
extern "C" void* __real__Znwm(std::size_t);
extern "C" void* __real__Znam(std::size_t);

std::atomic<std::size_t> g_total_allocs{0};

void record_alloc() noexcept {
    g_total_allocs.fetch_add(1, std::memory_order_relaxed);
    if (g_in_audio_callback) {
        g_callback_allocs.fetch_add(1, std::memory_order_relaxed);
    }
}

extern "C" void* __wrap_malloc(std::size_t bytes) {
    record_alloc();
    return __real_malloc(bytes);
}

extern "C" void* __wrap_calloc(std::size_t count, std::size_t bytes) {
    record_alloc();
    return __real_calloc(count, bytes);
}

extern "C" void* __wrap_realloc(void* ptr, std::size_t bytes) {
    record_alloc();
    return __real_realloc(ptr, bytes);
}

extern "C" void* __wrap__Znwm(std::size_t bytes) {
    record_alloc();
    return __real__Znwm(bytes);
}

extern "C" void* __wrap__Znam(std::size_t bytes) {
    record_alloc();
    return __real__Znam(bytes);
}
#endif

void fill_sine(float* dst, unsigned frames, std::uint64_t& phase_sample) noexcept {
    const double omega = 2.0 * std::numbers::pi * kSineFreq / static_cast<double>(kSampleRate);
    for (unsigned i = 0; i < frames; ++i) {
        dst[i] = static_cast<float>(kSineAmp * std::sin(omega * static_cast<double>(phase_sample++)));
    }
}

double update_max_step(const float* stereo, unsigned frames, float& prev_l, float& prev_r, bool& has_prev) noexcept {
    double max_step = 0.0;
    for (unsigned i = 0; i < frames; ++i) {
        const float l = stereo[2 * i];
        const float r = stereo[2 * i + 1];
        require(std::isfinite(l) && std::isfinite(r), "non-finite stereo sample");
        require(std::abs(l) <= 0.430001f && std::abs(r) <= 0.430001f, "limiter ceiling exceeded");
        if (has_prev) {
            max_step = std::max(max_step, static_cast<double>(std::abs(l - prev_l)));
            max_step = std::max(max_step, static_cast<double>(std::abs(r - prev_r)));
        }
        prev_l = l;
        prev_r = r;
        has_prev = true;
    }
    return max_step;
}

void run_pcm(const float* in, float* out, unsigned frames) noexcept {
    g_in_audio_callback = true;
    const int ok = kz_pcm(in, out, frames, 1);
    g_in_audio_callback = false;
    require(ok == 1, "kz_pcm failed");
}

double test_distance_jump() noexcept {
    constexpr unsigned kFrames = 1024;
    std::array<float, kFrames> in{};
    std::array<float, 2 * kFrames> out{};
    std::uint64_t phase = 0;
    float prev_l = 0.0f;
    float prev_r = 0.0f;
    bool has_prev = false;

    require(kz_start(1, kSampleRate) == 1, "dist: kz_start");
    require(kz_scene(1.0, 0.0, 0.0, 1.0, 0.0) == 1, "dist: initial 1m");
    for (unsigned b = 0; b < 6; ++b) {
        fill_sine(in.data(), kFrames, phase);
        run_pcm(in.data(), out.data(), kFrames);
        (void)update_max_step(out.data(), kFrames, prev_l, prev_r, has_prev);
    }

    require(kz_scene(1.0, 0.0, 0.0, 5.0, 0.0) == 1, "dist: jump 5m");
    double jump_max_step = 0.0;
    for (unsigned b = 0; b < 4; ++b) {
        fill_sine(in.data(), kFrames, phase);
        run_pcm(in.data(), out.data(), kFrames);
        jump_max_step = std::max(jump_max_step, update_max_step(out.data(), kFrames, prev_l, prev_r, has_prev));
    }
    require(kz_read(3) == 0.0, "dist: invalid count");
    kz_stop();
    require(jump_max_step < kStepGate, "dist: max_step >= 0.02");
    return jump_max_step;
}

double test_azimuth_jump() noexcept {
    constexpr unsigned kFrames = 1024;
    std::array<float, kFrames> in{};
    std::array<float, 2 * kFrames> out{};
    std::uint64_t phase = 0;
    float prev_l = 0.0f;
    float prev_r = 0.0f;
    bool has_prev = false;

    require(kz_start(1, kSampleRate) == 1, "az: kz_start");
    require(kz_scene(0.0, 1.0, 0.0, 2.0, 0.0) == 1, "az: initial 2m left");
    for (unsigned b = 0; b < 6; ++b) {
        fill_sine(in.data(), kFrames, phase);
        run_pcm(in.data(), out.data(), kFrames);
        (void)update_max_step(out.data(), kFrames, prev_l, prev_r, has_prev);
    }

    require(kz_scene(0.0, -1.0, 0.0, 2.0, 0.0) == 1, "az: jump 2m right");
    double jump_max_step = 0.0;
    for (unsigned b = 0; b < 4; ++b) {
        fill_sine(in.data(), kFrames, phase);
        run_pcm(in.data(), out.data(), kFrames);
        jump_max_step = std::max(jump_max_step, update_max_step(out.data(), kFrames, prev_l, prev_r, has_prev));
    }
    require(kz_read(3) == 0.0, "az: invalid count");
    kz_stop();
    require(jump_max_step < kStepGate, "az: max_step >= 0.02");
    return jump_max_step;
}

double test_rapid_retrigger() noexcept {
    constexpr unsigned kFrames = 64;
    std::array<float, kFrames> in{};
    std::array<float, 2 * kFrames> out{};
    std::uint64_t phase = 0;
    float prev_l = 0.0f;
    float prev_r = 0.0f;
    bool has_prev = false;

    require(kz_start(1, kSampleRate) == 1, "rapid: kz_start");
    require(kz_scene(1.0, 0.0, 0.0, 1.0, 0.0) == 1, "rapid: initial");
    for (unsigned b = 0; b < 40; ++b) {
        fill_sine(in.data(), kFrames, phase);
        run_pcm(in.data(), out.data(), kFrames);
        (void)update_max_step(out.data(), kFrames, prev_l, prev_r, has_prev);
    }

    double max_step = 0.0;
    for (unsigned k = 0; k < 24; ++k) {
        const double left = (k & 1u) == 0u ? 1.0 : -1.0;
        const double dist = 1.0 + static_cast<double>(k % 5u);
        require(kz_scene(0.2, left, 0.0, dist, 0.0) == 1, "rapid: kz_scene");
        fill_sine(in.data(), kFrames, phase);
        run_pcm(in.data(), out.data(), kFrames);
        max_step = std::max(max_step, update_max_step(out.data(), kFrames, prev_l, prev_r, has_prev));
    }
    for (unsigned b = 0; b < 16; ++b) {
        fill_sine(in.data(), kFrames, phase);
        run_pcm(in.data(), out.data(), kFrames);
        max_step = std::max(max_step, update_max_step(out.data(), kFrames, prev_l, prev_r, has_prev));
    }
    kz_stop();
    require(max_step < kStepGate, "rapid: max_step >= 0.02");
    return max_step;
}

double test_cold_start_instant() noexcept {
    constexpr unsigned kFrames = 1024;
    std::array<float, kFrames> in{};
    std::array<float, 2 * kFrames> out{};
    for (unsigned i = 0; i < kFrames; ++i) {
        in[i] = 0.055f * std::sin(0.003f * static_cast<float>(i));
    }
    require(kz_start(1, kSampleRate) == 1, "cold: kz_start");
    require(kz_scene(0.0, 1.0, 0.0, 5.0, 0.0) == 1, "cold: initial 5m left");
    double energy = 0.0;
    for (unsigned b = 0; b < 4; ++b) {
        run_pcm(in.data(), out.data(), kFrames);
        for (float s : out) {
            require(std::isfinite(s) && std::abs(s) <= 0.430001f, "cold: invalid sample");
            energy += static_cast<double>(s) * static_cast<double>(s);
        }
    }
    kz_stop();
    require(energy > 0.0, "cold: silent");
    return energy;
}

std::size_t test_million_frame_stress() noexcept {
    constexpr unsigned kFrames = 1024;
    constexpr unsigned kBlocks = 1000;
    std::array<float, kFrames> in{};
    std::array<float, 2 * kFrames> out{};
    std::uint64_t phase = 0;

    require(kz_start(1, kSampleRate) == 1, "stress: kz_start");
    require(kz_scene(1.0, 0.0, 0.0, 2.0, 0.0) == 1, "stress: initial");
    const std::size_t before = g_callback_allocs.load(std::memory_order_relaxed);
    std::size_t subnormals = 0;
    for (unsigned b = 0; b < kBlocks; ++b) {
        if ((b & 31u) == 15u) {
            const double angle = 0.37 * static_cast<double>(b);
            const double dist = 1.0 + static_cast<double>(b % 7u);
            require(kz_scene(std::cos(angle), std::sin(angle), 0.1, dist, 0.0) == 1, "stress: scene");
        }
        if (b < 800) {
            fill_sine(in.data(), kFrames, phase);
        } else {
            in.fill(0.0f);
        }
        run_pcm(in.data(), out.data(), kFrames);
        for (float s : out) {
            require(std::isfinite(s) && std::abs(s) <= 0.430001f, "stress: sample range");
            if (std::fpclassify(s) == FP_SUBNORMAL) {
                ++subnormals;
            }
        }
    }
    const std::size_t allocs = g_callback_allocs.load(std::memory_order_relaxed) - before;
    kz_stop();
    require(allocs == 0, "stress: callback_allocations != 0");
    require(subnormals == 0, "stress: subnormals != 0");
    return allocs;
}

}  // namespace

int main() {
#if defined(L167_WRAP_ALLOC)
    void* probe = std::malloc(16);
    require(probe != nullptr && g_total_allocs.load(std::memory_order_relaxed) > 0, "wrap_malloc self-check");
    std::free(probe);
#endif
    const double dist_step = test_distance_jump();
    const double az_step = test_azimuth_jump();
    const double rapid_step = test_rapid_retrigger();
    const double cold_energy = test_cold_start_instant();
    const std::size_t stress_allocs = test_million_frame_stress();
    std::printf(
        "{\"dist_jump_max_step\":%.6f,\"azimuth_jump_max_step\":%.6f,\"rapid_retrigger_max_step\":%.6f,"
        "\"cold_start_energy\":%.6f,\"million_frame_allocs\":%zu,\"status\":\"ok\"}\n",
        dist_step, az_step, rapid_step, cold_energy, stress_allocs);
    return 0;
}
