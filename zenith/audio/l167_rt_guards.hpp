// 【模块职责】为实时音频回调提供无锁无堆的非正规浮点冲零与跨平台 RAII FTZ/DAZ 控制字守卫。
// 【上下游】被 Biquad、Beat、Filter、Ear、Mixer 与 RoomBus 复用；仅读写当前音频线程浮点控制寄存器。
// 【线程模型与不变量】所有接口标记 noexcept，零堆分配、零锁、零 IO；离开回调作用域时逐比特恢复原始控制字。
// 【修改指南】核查 x86-64/SSE2、ARM64 与回退架构编译，并用静音衰减探针验证 MXCSR/FPCR 逐比特还原与零非正规数。
#pragma once

#include <cmath>
#include <cstdint>

#if defined(__x86_64__) || defined(_M_X64) || defined(__SSE2__) || defined(__SSE__) || \
    (defined(_M_IX86_FP) && _M_IX86_FP >= 1)
#include <xmmintrin.h>
#endif

namespace zenith::audio {

inline double flush_denormal(double v) noexcept {
    return std::abs(v) < 1e-24 ? 0.0 : v;
}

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
