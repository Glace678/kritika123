// 【模块职责】并发压测 Mixer 原子遥测与 RoomBus 声学双缓冲，核验 TSan 零告警与音频回调零堆分配。
// 【上游入口与下游输出】链接 callback.cpp 导出符号，分别在音频线程与控制线程并发调用并输出单行核验摘要。
// 【线程模型与不变量】48 kHz 单生产者单消费者，停流后再注销；支持 -fsanitize=thread 与 --wrap 分配拦截两种构建。
// 【安全修改指南（供人类与轻量 AI 阅读）】勿在音频回调内加锁或分配内存；修改测试参数后需同时重跑 TSan 与分配核验。

#include <array>
#include <atomic>
#include <cmath>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <thread>

namespace {

using ReadPcm = void (*)(const float*, float*, std::uint32_t, int, int);
using Registrar = void (*)(ReadPcm);

extern "C" {
int kz_start(unsigned, unsigned) noexcept;
int kz_attach(Registrar) noexcept;
void kz_stop() noexcept;
int kz_scene(double, double, double, double, double) noexcept;
int kz_strike(unsigned, double, unsigned, unsigned) noexcept;
int kz_accent() noexcept;
double kz_read(unsigned) noexcept;
int kz_pcm(const float*, float*, unsigned, int) noexcept;
int kz_p18_mesh(const double*, unsigned, const std::uint32_t*, unsigned) noexcept;
int kz_p18_scene(const double*, const double*, double, unsigned, double) noexcept;
int kz_p18_intensity(double) noexcept;
int kz_p18_read(double*, unsigned) noexcept;
}

constexpr unsigned kFrames = 1024;
constexpr unsigned kAudioBlocks = 400;
using StereoBlock = std::array<float, 2 * kFrames>;
using MonoBlock = std::array<float, kFrames>;

ReadPcm g_callback{};
std::atomic<std::size_t> g_callback_allocs{0};
thread_local bool g_in_audio_callback = false;

void check(bool condition, const char* label) noexcept {
    if (!condition) {
        std::fprintf(stderr, "l167_rt_audit_probe failed: %s\n", label);
        std::abort();
    }
}

void register_callback(ReadPcm stream) noexcept {
    g_callback = stream;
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

void fill_stereo_input(StereoBlock& block) noexcept {
    for (unsigned i = 0; i < block.size(); ++i) {
        block[i] = 0.06f * std::sin(0.004f * static_cast<float>(i));
    }
}

void fill_mono_input(MonoBlock& block) noexcept {
    for (unsigned i = 0; i < block.size(); ++i) {
        block[i] = 0.15f * std::sin(0.12f * static_cast<float>(i));
    }
}

void validate_stereo_output(const StereoBlock& out, double& energy) noexcept {
    for (float sample : out) {
        check(std::isfinite(sample), "non-finite mixer output");
        check(std::abs(sample) <= 0.430001f, "limiter ceiling exceeded");
        energy += static_cast<double>(sample) * static_cast<double>(sample);
    }
}

void validate_read_snapshot() noexcept {
    const double bpm = kz_read(0);
    const double amount = kz_read(1);
    const double rejected = kz_read(2);
    const double invalid = kz_read(3);
    const double active = kz_read(4);
    check(std::isfinite(bpm) && bpm >= 55.0 && bpm <= 185.0, "bpm out of range");
    check(std::isfinite(amount) && amount >= 0.0 && amount <= 1.0, "amount out of range");
    check(std::isfinite(rejected) && rejected >= 0.0, "rejected negative");
    check(invalid == 0.0, "unexpected invalid count");
    check(std::isfinite(active) && active >= 0.0 && active <= 8.0, "active out of range");
    check(kz_read(5) == -1.0, "out-of-bounds read index");
}

double run_concurrent_mixer_stress() noexcept {
    StereoBlock input{};
    StereoBlock output{};
    fill_stereo_input(input);
    check(kz_start(2, 48000) == 1, "kz_start(impact)");
    check(kz_attach(register_callback) == 1 && g_callback != nullptr, "kz_attach");
    std::atomic<bool> done{false};
    double energy = 0.0;
    std::thread audio_thread([&]() {
        for (unsigned block = 0; block < kAudioBlocks; ++block) {
            g_in_audio_callback = true;
            g_callback(input.data(), output.data(), kFrames, 2, 2);
            g_in_audio_callback = false;
            validate_stereo_output(output, energy);
        }
        done.store(true, std::memory_order_release);
    });
    unsigned step = 0;
    while (!done.load(std::memory_order_acquire)) {
        const double angle = 0.05 * static_cast<double>(step & 127u);
        kz_scene(std::cos(angle), std::sin(angle), 0.1, 2.5, 0.0);
        kz_strike(step % 10u, 3.0, step % 5u, step & 1u);
        if ((step & 7u) == 0u) {
            kz_accent();
        }
        validate_read_snapshot();
        ++step;
    }
    audio_thread.join();
    check(energy > 0.0, "mixer output silent");
    kz_stop();
    check(g_callback == nullptr, "callback not detached");
    return energy;
}

void validate_roombus_snapshot(double& last_frames) noexcept {
    double state[22]{};
    check(kz_p18_read(state, 22) == 1, "concurrent kz_p18_read");
    for (unsigned i = 0; i < 22; ++i) {
        check(std::isfinite(state[i]), "non-finite roombus snapshot");
    }
    check(state[9] >= last_frames, "haptic frames regressed");
    last_frames = state[9];
    for (unsigned b = 0; b < 3; ++b) {
        check(state[10 + b] >= 0.0 && state[13 + b] >= 0.0, "negative haptic energy");
    }
    check(state[16] >= 0.0 && state[16] <= 1.0 && state[17] >= 0.0 && state[17] <= 1.0,
          "haptic motor advice out of range");
}

void verify_roombus_scene_contract(const double src_a[3], const double src_b[3],
                                   const double ear[3]) noexcept {
    check(kz_p18_scene(src_b, ear, 0.25, 8, 0.2) == 1, "kz_p18_scene B");
    double state[22]{};
    check(kz_p18_read(state, 22) == 1, "kz_p18_read B");
    const double expected_direct = std::sqrt(4.0 * 4.0 + 1.0 * 1.0);
    check(std::abs(state[0] - expected_direct) < 1e-9, "triple buffer active slot mismatch");
    check(state[9] > 0.0, "expected haptic analysis frames");
    for (unsigned i = 0; i < 64; ++i) {
        kz_scene(1.0, 0.0, 0.0, 2.0, 0.0);
    }
    check(kz_p18_scene(src_a, ear, 0.0, 8, 0.2) == 0, "expected queue-full rejection");
    check(kz_p18_read(state, 22) == 1, "kz_p18_read after rejected scene");
    check(std::abs(state[0] - expected_direct) < 1e-9, "rejected scene corrupted active slot");
}

double run_roombus_audit() noexcept {
    MonoBlock mono{};
    StereoBlock stereo{};
    fill_mono_input(mono);
    check(kz_start(1, 48000) == 1, "kz_start(source)");
    check(kz_p18_mesh(nullptr, 0, nullptr, 0) == 1, "kz_p18_mesh");
    const double src_a[3]{2.0, 0.0, 1.5};
    const double src_b[3]{4.0, 1.0, 1.5};
    const double ear[3]{0.0, 0.0, 1.5};
    check(kz_p18_scene(src_a, ear, 0.0, 8, 0.2) == 1, "kz_p18_scene A");
    check(kz_p18_intensity(0.75) == 1, "kz_p18_intensity");
    std::atomic<bool> done{false};
    double energy = 0.0;
    std::thread pcm_thread([&]() {
        for (unsigned block = 0; block < 160; ++block) {
            g_in_audio_callback = true;
            const int ok = kz_pcm(mono.data(), stereo.data(), kFrames, 1);
            g_in_audio_callback = false;
            check(ok == 1, "kz_pcm source");
            for (float s : stereo) {
                check(std::isfinite(s) && std::abs(s) <= 1.0f, "invalid roombus sample");
                energy += static_cast<double>(s) * static_cast<double>(s);
            }
        }
        done.store(true, std::memory_order_release);
    });
    unsigned step = 0;
    unsigned scene_updates = 0;
    double last_frames = 0.0;
    while (!done.load(std::memory_order_acquire)) {
        const double x = 1.5 + 3.0 * static_cast<double>(step & 7u) / 7.0;
        const double src[3]{x, (step & 1u) ? 0.5 : -0.5, 1.5};
        if (kz_p18_scene(src, ear, 0.05 * static_cast<double>(step & 15u), 8, 0.2) == 1) {
            ++scene_updates;
        }
        const double value = 0.1 + 0.8 * static_cast<double>(step & 15u) / 15.0;
        check(kz_p18_intensity(value) == 1, "concurrent kz_p18_intensity");
        validate_roombus_snapshot(last_frames);
        validate_read_snapshot();
        ++step;
    }
    pcm_thread.join();
    check(scene_updates > 0, "expected concurrent kz_p18_scene updates");
    check(kz_pcm(mono.data(), stereo.data(), kFrames, 1) == 1, "kz_pcm drain");
    verify_roombus_scene_contract(src_a, src_b, ear);
    kz_stop();
    return energy;
}

}  // namespace

int main() {
#if defined(L167_WRAP_ALLOC)
    void* probe = std::malloc(16);
    check(probe != nullptr && g_total_allocs.load(std::memory_order_relaxed) > 0, "wrap_malloc self-check");
    std::free(probe);
#endif
    const double mixer_energy = run_concurrent_mixer_stress();
    const double room_energy = run_roombus_audit();
    const std::size_t cb_allocs = g_callback_allocs.load(std::memory_order_relaxed);
    check(cb_allocs == 0, "non-zero callback heap allocations");
    std::printf(
        "{\"mixer_energy\":%.6f,\"roombus_energy\":%.6f,\"callback_allocations\":%zu,\"status\":\"ok\"}\n",
        mixer_energy, room_energy, cb_allocs);
    return 0;
}
