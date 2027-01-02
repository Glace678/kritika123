// 【模块职责】提供音频回调末级的非有限熔断、非规格化数清零、跨平台 RAII FTZ/DAZ 守卫、一阶超低频隔直、0 dBFS 安全钳位与 BS.1770-4 软限幅。
// 【上游入口与下游输出】供 Mixer、RoomBus、Hoa16、Biquad、Beat、Filter、Ear 调用，输入原始双精度/浮点样本并输出受限安全样本。
// 【线程模型与不变量】逐样本无锁、无堆分配、noexcept；遇 NaN/Inf 自动复位内部状态并输出 0；离开回调作用域时逐比特恢复浮点控制字。
// 【安全修改指南（供人类与轻量 AI 阅读）】保持极点 R=0.9993 与 0.30/0.43 软限幅拐点，核查 x86-64/SSE2、ARM64 与回退架构编译，变更后须跑故障注入与衰减探针回归。

#pragma once

#include <algorithm>
#include <cmath>
#include <cstdint>

#if defined(__x86_64__) || defined(_M_X64) || defined(__SSE2__) || defined(__SSE__) || \
    (defined(_M_IX86_FP) && _M_IX86_FP >= 1)
#include <xmmintrin.h>
#endif

namespace zenith::audio {

inline double flush_denormal(double value) noexcept {
    constexpr double threshold = 1e-24;
    if (!std::isfinite(value)) {
        return 0.0;
    }
    return std::abs(value) < threshold ? 0.0 : value;
}

inline float sanitize_clamp(double value) noexcept {
    if (!std::isfinite(value)) {
        return 0.0f;
    }
    return static_cast<float>(std::clamp(value, -1.0, 1.0));
}

inline float limit(double sample) noexcept {
    if (!std::isfinite(sample)) {
        return 0.0f;
    }
    // BS.1770-4 附件二四相插值：最大行绝对值和 16571/8192；上界 0.43 留出相间峰值余量。
    const double amplitude = std::abs(sample);
    if (amplitude <= 0.30) {
        return std::clamp(static_cast<float>(sample), -1.0f, 1.0f);
    }
    const double excess = amplitude - 0.30;
    const double eased = 0.30 + (0.13 * excess) / (0.13 + excess);
    const float shaped = static_cast<float>(std::copysign(eased, sample));
    return std::isfinite(shaped) ? std::clamp(shaped, -1.0f, 1.0f) : 0.0f;
}

struct DcBlocker {
    static constexpr double pole = 0.9993;
    double prev_in{};
    double prev_out{};

    void reset() noexcept {
        prev_in = 0.0;
        prev_out = 0.0;
    }

    double process(double x) noexcept {
        if (!std::isfinite(x)) {
            reset();
            return 0.0;
        }
        const double y = x - prev_in + pole * prev_out;
        if (!std::isfinite(y)) {
            reset();
            return 0.0;
        }
        prev_in = flush_denormal(x);
        prev_out = flush_denormal(y);
        return prev_out;
    }
};

class ScopedDenormalGuard {
#if defined(__x86_64__) || defined(_M_X64) || defined(__SSE2__) || \
    (defined(_M_IX86_FP) && _M_IX86_FP >= 2)
    static constexpr unsigned kFtzBit = 0x8000U;
    static constexpr unsigned kDazBit = 0x0040U;
    unsigned saved_mxcsr_{};
#elif defined(__SSE__) || (defined(_M_IX86_FP) && _M_IX86_FP >= 1)
    static constexpr unsigned kFtzBit = 0x8000U;
    unsigned saved_mxcsr_{};
#elif defined(__aarch64__)
    static constexpr std::uint64_t kFpcrFzBit = 1ULL << 24;
    std::uint64_t saved_fpcr_{};
#endif

public:
    ScopedDenormalGuard() noexcept {
#if defined(__x86_64__) || defined(_M_X64) || defined(__SSE2__) || \
    (defined(_M_IX86_FP) && _M_IX86_FP >= 2)
        saved_mxcsr_ = _mm_getcsr();
        _mm_setcsr(saved_mxcsr_ | kFtzBit | kDazBit);
#elif defined(__SSE__) || (defined(_M_IX86_FP) && _M_IX86_FP >= 1)
        saved_mxcsr_ = _mm_getcsr();
        _mm_setcsr(saved_mxcsr_ | kFtzBit);
#elif defined(__aarch64__)
        __asm__ __volatile__("mrs %0, fpcr" : "=r"(saved_fpcr_));
        const std::uint64_t next = saved_fpcr_ | kFpcrFzBit;
        __asm__ __volatile__("msr fpcr, %0" : : "r"(next));
#endif
    }

    ~ScopedDenormalGuard() noexcept {
#if defined(__x86_64__) || defined(_M_X64) || defined(__SSE2__) || defined(__SSE__) || \
    (defined(_M_IX86_FP) && _M_IX86_FP >= 1)
        _mm_setcsr(saved_mxcsr_);
#elif defined(__aarch64__)
        __asm__ __volatile__("msr fpcr, %0" : : "r"(saved_fpcr_));
#endif
    }

    ScopedDenormalGuard(const ScopedDenormalGuard&) = delete;
    ScopedDenormalGuard& operator=(const ScopedDenormalGuard&) = delete;
    ScopedDenormalGuard(ScopedDenormalGuard&&) = delete;
    ScopedDenormalGuard& operator=(ScopedDenormalGuard&&) = delete;
};

}  // namespace zenith::audio
