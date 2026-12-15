// 【模块职责】离线检验自编音频模块的注册、停流、插值、重复调用和分配计数。
// 【上游入口与下游输出】Linux 宿主模拟公开的停流注册契约并调用真实混音入口；逐块打印时间和实际输出校验。
// 【线程模型与不变量】不载入游戏或第三方音频库；串行测 1024 帧。GNU 链接计数只覆盖本次链接的目标文件。
// 【安全修改指南（供人类与轻量 AI 阅读）】先验证计数正例，保留最大值和每一块的原始值；不可用主机证据代替真实设备。

#include <array>
#include <chrono>
#include <cmath>
#include <cstdint>
#include <cstdio>
#include <cstdlib>

using ReadPcm = void (*)(const float*, float*, std::uint32_t, int, int);
using Registrar = void (*)(ReadPcm);
extern "C" int kz_start(unsigned, unsigned) noexcept;
extern "C" int kz_scene(double, double, double, double, double) noexcept;
extern "C" int kz_strike(unsigned, double, unsigned, unsigned) noexcept;
extern "C" int kz_accent() noexcept;
extern "C" int kz_attach(Registrar) noexcept;
extern "C" int kz_pcm(const float*, float*, unsigned, int) noexcept;
extern "C" double kz_read(unsigned) noexcept;
extern "C" void kz_stop() noexcept;

static volatile std::size_t allocations{};
static ReadPcm mixed{};
constexpr unsigned frames = 1024;
using Block = std::array<float, 2 * frames>;

extern "C" void* __real_malloc(std::size_t);
extern "C" void* __real_calloc(std::size_t, std::size_t);
extern "C" void* __real_realloc(void*, std::size_t);
extern "C" void* __real__Znwm(std::size_t);
extern "C" void* __real__Znam(std::size_t);

extern "C" void* __wrap_malloc(std::size_t bytes) {
    allocations = allocations + 1;
    return __real_malloc(bytes);
}

extern "C" void* __wrap_calloc(std::size_t count, std::size_t bytes) {
    allocations = allocations + 1;
    return __real_calloc(count, bytes);
}

extern "C" void* __wrap_realloc(void* ptr, std::size_t bytes) {
    allocations = allocations + 1;
    return __real_realloc(ptr, bytes);
}

extern "C" void* __wrap__Znwm(std::size_t bytes) {
    allocations = allocations + 1;
    return __real__Znwm(bytes);
}

extern "C" void* __wrap__Znam(std::size_t bytes) {
    allocations = allocations + 1;
    return __real__Znam(bytes);
}

static void check(bool expression) {
    if (!expression) {
        std::abort();
    }
}

static void publish(ReadPcm stream) {
    mixed = stream;
}

static void controls() {
    Block input{};
    Block output{};
    input[1] = 0.625f;
    output.fill(1.0f);
    check(!kz_start(2, 44100));
    check(kz_start(0, 48000) && kz_attach(publish) && mixed);
    check(!kz_attach(publish) && !kz_start(1, 48000) && !kz_pcm(input.data(), output.data(), frames, 2));
    mixed(input.data(), output.data(), frames, 1, 2);
    check(kz_read(3) == 1.0 && output == Block{});
    mixed(input.data(), output.data(), frames, 2, 2);
    check(input == output);
    kz_stop();
    check(!mixed && kz_read(0) == -1.0);
    check(kz_start(1, 48000) && !kz_attach(publish));
    check(!kz_pcm(input.data(), input.data(), frames, 1));
    check(!kz_scene(0, 0, 0, 1, 0));
    check(!kz_scene(1, 0, 0, 0, 0));
    for (unsigned index = 0; index < 64; ++index) {
        check(kz_scene(1, 0, 0, 1, 0));
    }
    check(!kz_scene(1, 0, 0, 1, 0));
    check(kz_pcm(input.data(), output.data(), frames, 1));
    check(kz_scene(1, 0, 0, 1, 0));
    kz_stop();
}

static void configure(unsigned mode, unsigned voices) {
    check(kz_start(mode, 48000));
    check(kz_scene(0.3, 0.8, 0.1, 3.0, 0.0));
    if (mode == 2) {
        check(kz_attach(publish) && mixed);
        for (unsigned index = 0; index < voices; ++index) {
            check(kz_strike(index, 5.0, 4, 1));
        }
        check(kz_accent());
    }
}

static void trial(unsigned mode, unsigned voices) {
    using Timer = std::chrono::steady_clock;
    Block input{};
    Block output{};
    std::array<long long, 100> nanos{};
    double energy = 0;
    for (unsigned index = 0; index < input.size(); ++index) {
        input[index] = 0.055f * std::sin(0.003f * index);
    }
    configure(mode, voices);
    const auto before = allocations;
    for (auto& duration : nanos) {
        const auto start = Timer::now();
        if (mixed) {
            mixed(input.data(), output.data(), frames, 2, 2);
        } else {
            check(kz_pcm(input.data(), output.data(), frames, 1));
        }
        const auto diff = Timer::now() - start;
        duration = std::chrono::duration_cast<std::chrono::nanoseconds>(diff).count();
        for (const double sample : output) {
            check(std::abs(sample) <= 0.430001);
            energy += sample * sample;
        }
    }
    const auto requests = allocations - before;
    check(energy > 0 && !requests && !kz_read(2) && !kz_read(3));
    kz_stop();
    check(!mixed);
    std::printf("%u,%u,%zu,%.12f", mode, voices, requests, energy);
    for (auto ns : nanos) {
        std::printf(",%lld", ns);
    }
    std::puts("");
}

int main() {
    auto* ptr = std::malloc(1);
    check(ptr && allocations == 1);
    std::free(ptr);
    controls();
    trial(1, 0);
    trial(2, 1);
    trial(2, 8);
}
