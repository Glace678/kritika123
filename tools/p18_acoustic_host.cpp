// 【模块职责】计量独立本机 PCM 音频块与频谱提取器，确认链接到的五种分配调用数及反相测试。
// 【上下游】静态链接同一生产对象，产生单行 JSON；不访问输出硬件、游戏或网络。
// 【不变量】分配仪器先自校；48 kHz 双声道、真实 1024 帧块；热时延只是本机，不是硬件马达。
// 【修改指南】不得把链接时拦到的符号写成全进程跟踪，也不能用纯数值替代主观听测。
#include <array>
#include <chrono>
#include <cmath>
#include <cstdint>
#include <cstdio>
#include <cstdlib>

#include "../zenith/audio/p18_haptics.hpp"
extern "C" int kz_start(unsigned, unsigned) noexcept;
extern "C" int kz_pcm(const float*, float*, unsigned, int) noexcept;
extern "C" void kz_stop() noexcept;
extern "C" int kz_p18_mesh(const double*, unsigned, const std::uint32_t*, unsigned) noexcept;
extern "C" int kz_p18_scene(const double*, const double*, double, unsigned, double) noexcept;
extern "C" int kz_p18_read(double*, unsigned) noexcept;
extern "C" int kz_p18_intensity(double) noexcept;
static volatile std::size_t allocations{};
extern "C" void* __real_malloc(std::size_t);
extern "C" void* __real_calloc(std::size_t, std::size_t);
extern "C" void* __real_realloc(void*, std::size_t);
extern "C" void* __real__Znwm(std::size_t);
extern "C" void* __real__Znam(std::size_t);
extern "C" void* __wrap_malloc(std::size_t s) {
    allocations = allocations + 1;
    return __real_malloc(s);
}
extern "C" void* __wrap_calloc(std::size_t s, std::size_t n) {
    allocations = allocations + 1;
    return __real_calloc(s, n);
}
extern "C" void* __wrap_realloc(void* p, std::size_t n) {
    allocations = allocations + 1;
    return __real_realloc(p, n);
}
extern "C" void* __wrap__Znwm(std::size_t n) {
    allocations = allocations + 1;
    return __real__Znwm(n);
}
extern "C" void* __wrap__Znam(std::size_t n) {
    allocations = allocations + 1;
    return __real__Znam(n);
}

static void need(bool x) {
    if (!x) {
        std::abort();
    }
}
using Clock = std::chrono::steady_clock;
static std::array<float, 1024> in{};
static std::array<float, 2048> out{};
int main() {
    auto* check = __wrap_malloc(43);
    need(check && allocations > 0);
    std::free(check);
    need(kz_start(1, 48000));
    need(kz_p18_mesh(nullptr, 0, nullptr, 0));
    double s[]{2, 0, 2}, l[]{0, 0, 2};
    need(kz_p18_scene(s, l, 0, 8, .2));
    need(kz_p18_intensity(.8));
    for (unsigned j = 0; j < 1024; j++) {
        in[j] = float(.18 * std::sin(j * .15));
    }
    auto old = allocations;
    double energy = 0;
    std::int64_t peak = 0;
    for (unsigned b = 0; b < 64; b++) {
        auto t = Clock::now();
        need(kz_pcm(in.data(), out.data(), 1024, 1));
        auto ns = std::chrono::duration_cast<std::chrono::nanoseconds>(Clock::now() - t).count();
        peak = std::max<std::int64_t>(peak, ns);
        for (float x : out) {
            need(std::isfinite(x) && std::abs(x) <= 1);
            energy += x * x;
        }
    }
    auto counted = allocations - old;
    need(counted == 0 && energy > 0);
    double state[22]{};
    need(kz_p18_read(state, 22));
    need(kz_p18_intensity(0));
    need(kz_p18_read(state, 22));
    need(state[16] == 0 && state[17] == 0 && state[9] > 0);
    kz_stop();
    zenith::acoustic18::SpectralTouch anti;
    for (unsigned j = 0; j < 48000; j++) {
        double x = .3 * std::sin(6.283185307179586 * 110 * j / 48000.);
        anti.feed(x, -x);
    }
    need(anti.raw[1] > .18 && anti.raw[0] < .02 && anti.raw[2] < .02);
    std::printf(
        "{\"callback_allocations\":%zu,\"actual_blocks\":64,\"frames_per_block\":1024,\"samples_"
        "energy\":%.7f,\"max_callback_ns\":%lld,\"haptic_updates\":%.0f,\"muted\":true,\"antiphase_"
        "raw\":[%.8f,%.8f,%.8f]}\n",
        counted, energy, (long long)peak, state[9], anti.raw[0], anti.raw[1], anti.raw[2]);
}
