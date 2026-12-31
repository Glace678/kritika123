// 【职责】跨平台单调时钟纳秒读取、防回拨饱和差分与便携式 128 位整数累加辅助。
// 【上下游】供 l170_pacing_histogram.cpp 与 pacing_witness.cpp 共用，不引入第三方依赖。
// 【不变量】回拨永不产生无符号下溢；Win32 QPC 采用防溢出拆分换算；不依赖 __uint128_t。
// 【修改指南】修改后须通过 l170-pacing-selftest 的回拨、10s 挂起与 128 位进位回归验证。
#pragma once

#include <cmath>
#include <cstdint>
#include <limits>

#ifdef _WIN32
#ifndef NOMINMAX
#define NOMINMAX
#endif
#include <windows.h>
#else
#include <chrono>
#endif

struct L170Uint128 {
    uint64_t lo;
    uint64_t hi;
};

inline L170Uint128 l170_u128_add_u64(L170Uint128 acc, uint64_t value, uint64_t* saturated_count) {
    const uint64_t lo = acc.lo + value;
    const uint64_t carry = (lo < acc.lo) ? 1ULL : 0ULL;
    if (carry && acc.hi == std::numeric_limits<uint64_t>::max()) {
        if (saturated_count && *saturated_count < std::numeric_limits<uint64_t>::max()) {
            ++(*saturated_count);
        }
        return {std::numeric_limits<uint64_t>::max(), std::numeric_limits<uint64_t>::max()};
    }
    return {lo, acc.hi + carry};
}

inline double l170_u128_to_double_ns(L170Uint128 value) {
    return std::ldexp(static_cast<double>(value.hi), 64) + static_cast<double>(value.lo);
}

inline double l170_u128_to_double_ms(L170Uint128 value) {
    return l170_u128_to_double_ns(value) / 1e6;
}

inline uint64_t l170_qpc_ticks_to_ns(int64_t ticks, int64_t freq) {
    if (ticks <= 0 || freq <= 0) {
        return 0ULL;
    }
    const uint64_t t = static_cast<uint64_t>(ticks);
    const uint64_t f = static_cast<uint64_t>(freq);
    const uint64_t sec = t / f;
    const uint64_t rem = t % f;
    return sec * 1000000000ULL + (rem * 1000000000ULL) / f;
}

inline uint64_t l170_monotonic_now_ns_impl() {
#ifdef _WIN32
    LARGE_INTEGER freq{};
    LARGE_INTEGER counter{};
    if (!QueryPerformanceFrequency(&freq) || !QueryPerformanceCounter(&counter)) {
        return 0ULL;
    }
    return l170_qpc_ticks_to_ns(counter.QuadPart, freq.QuadPart);
#else
    const auto now = std::chrono::steady_clock::now().time_since_epoch();
    const auto ns = std::chrono::duration_cast<std::chrono::nanoseconds>(now).count();
    if (ns <= 0) {
        return 0ULL;
    }
    return static_cast<uint64_t>(ns);
#endif
}

inline uint64_t l170_monotonic_delta_ns_impl(uint64_t prev_ns,
                                             uint64_t curr_ns,
                                             uint64_t* rollback_count) {
    if (curr_ns >= prev_ns) {
        return curr_ns - prev_ns;
    }
    if (rollback_count && *rollback_count < std::numeric_limits<uint64_t>::max()) {
        ++(*rollback_count);
    }
    return 0ULL;
}
