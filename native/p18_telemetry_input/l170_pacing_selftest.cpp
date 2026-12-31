// 【职责】L170 单调时钟防回拨、分段线性/HDR 混合直方图与 telemetry 有限性边界的独立自测。
// 【上下游】由 Makefile 构建为 l170-pacing-selftest，直接验证 C ABI 与精确离线参考值。
// 【不变量】全确定性输入，无网络/外设依赖；全部断言失败立即非零退出。
// 【修改指南】新增验收场景须保持单函数 50 行内并给出精确数值判据。
#include <algorithm>
#include <cmath>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <limits>
#include <vector>

#include "l170_monotonic_clock.h"
#include "l170_pacing_histogram.h"
#include "telemetry.h"

namespace {

void check(bool cond, const char* msg) {
    if (!cond) {
        std::fprintf(stderr, "FAIL: %s\n", msg);
        std::exit(1);
    }
}

void check_summary_finite(const L170PacingSummary& s) {
    check(std::isfinite(s.min_ms) && std::isfinite(s.max_ms) && std::isfinite(s.mean_ms),
          "min/max/mean must be finite");
    check(std::isfinite(s.p50_ms) && std::isfinite(s.p95_ms), "p50/p95 must be finite");
    check(std::isfinite(s.p99_ms) && std::isfinite(s.p99_9_ms), "p99/p99_9 must be finite");
    check(std::isfinite(s.low_1pct_frame_ms) && std::isfinite(s.low_1pct_fps),
          "low_1pct must be finite");
    check(std::isfinite(s.low_0_1pct_frame_ms) && std::isfinite(s.low_0_1pct_fps),
          "low_0_1pct must be finite");
}

void test_telemetry_finiteness() {
    const double huge = 1e308;
    const double j_huge = p18_arrival_jitter(huge, huge);
    check(std::isfinite(j_huge) && j_huge == huge, "p18_arrival_jitter(1e308, 1e308) == 1e308");
    check(p18_arrival_jitter(std::numeric_limits<double>::quiet_NaN(), 1.0) == -1.0,
          "p18_arrival_jitter(NAN, 1.0) == -1.0");
    check(p18_arrival_jitter(1.0, std::numeric_limits<double>::infinity()) == -1.0,
          "p18_arrival_jitter(1.0, INF) == -1.0");
    check(p18_arrival_jitter(-1.0, 1.0) == -1.0, "p18_arrival_jitter(-1.0, 1.0) == -1.0");

    const double w_huge_cpu = p18_frame_wait_ms(8.333, huge, 1.0);
    check(std::isfinite(w_huge_cpu) && w_huge_cpu == 0.0,
          "p18_frame_wait_ms(8.333, 1e308, 1.0) == 0.0");
    const double w_huge_safety = p18_frame_wait_ms(8.333, 1.0, huge);
    check(std::isfinite(w_huge_safety) && w_huge_safety == 0.0,
          "p18_frame_wait_ms(8.333, 1.0, 1e308) == 0.0");
    check(p18_frame_wait_ms(std::numeric_limits<double>::quiet_NaN(), 1.0, 1.0) == 0.0,
          "p18_frame_wait_ms(NAN, 1.0, 1.0) == 0.0");
    check(std::abs(p18_frame_wait_ms(8.333, 2.0, 1.0) - 5.333) < 1e-12,
          "p18_frame_wait_ms normal wait");
}

void test_qpc_and_u128_helpers() {
    check(l170_qpc_ticks_to_ns(0, 10000000) == 0ULL, "qpc zero ticks");
    check(l170_qpc_ticks_to_ns(-5, 10000000) == 0ULL, "qpc negative ticks");
    check(l170_qpc_ticks_to_ns(10000000, 0) == 0ULL, "qpc zero freq");
    // 20 hours at 10 MHz: 720,000,000,000 ticks (ticks * 1e9 would overflow uint64_t).
    const int64_t ticks_20h = 720000000000LL;
    check(l170_qpc_ticks_to_ns(ticks_20h, 10000000LL) == 72000000000000ULL,
          "qpc split conversion avoids 64-bit multiplication overflow");
    uint64_t sat = 0;
    L170Uint128 acc{std::numeric_limits<uint64_t>::max() - 5ULL, 0ULL};
    acc = l170_u128_add_u64(acc, 10ULL, &sat);
    check(acc.hi == 1ULL && acc.lo == 4ULL && sat == 0ULL, "u128 carry works");
    L170Uint128 max128{std::numeric_limits<uint64_t>::max(), std::numeric_limits<uint64_t>::max()};
    max128 = l170_u128_add_u64(max128, 1ULL, &sat);
    check(max128.hi == std::numeric_limits<uint64_t>::max() && sat == 1ULL,
          "u128 saturates without wrap");
}

struct ExactOracle {
    double p50_ms = 0.0;
    double p95_ms = 0.0;
    double p99_ms = 0.0;
    double p99_9_ms = 0.0;
    double low_1pct_ms = 0.0;
    double low_0_1pct_ms = 0.0;
    uint64_t stutter_16_7 = 0;
    uint64_t stutter_33_3 = 0;
    uint64_t stutter_50 = 0;
    uint64_t stutter_100 = 0;
    uint64_t hang_1000 = 0;
    uint64_t delta_8 = 0;
    uint64_t delta_16 = 0;
};

ExactOracle compute_oracle(const std::vector<uint64_t>& samples) {
    ExactOracle o{};
    for (size_t i = 0; i < samples.size(); ++i) {
        const uint64_t dt = samples[i];
        o.stutter_16_7 += (dt > static_cast<uint64_t>(L170_STUTTER_16_7MS_NS)) ? 1ULL : 0ULL;
        o.stutter_33_3 += (dt > static_cast<uint64_t>(L170_STUTTER_33_3MS_NS)) ? 1ULL : 0ULL;
        o.stutter_50 += (dt > static_cast<uint64_t>(L170_STUTTER_50MS_NS)) ? 1ULL : 0ULL;
        o.stutter_100 += (dt > static_cast<uint64_t>(L170_STUTTER_100MS_NS)) ? 1ULL : 0ULL;
        o.hang_1000 += (dt > static_cast<uint64_t>(L170_HANG_1000MS_NS)) ? 1ULL : 0ULL;
        if (i > 0) {
            const uint64_t prev = samples[i - 1];
            const uint64_t jump = (dt >= prev) ? (dt - prev) : (prev - dt);
            o.delta_8 += (jump > static_cast<uint64_t>(L170_DELTA_8MS_NS)) ? 1ULL : 0ULL;
            o.delta_16 += (jump > static_cast<uint64_t>(L170_DELTA_16MS_NS)) ? 1ULL : 0ULL;
        }
    }
    std::vector<uint64_t> sorted = samples;
    std::sort(sorted.begin(), sorted.end());
    const size_t n = sorted.size();
    o.p50_ms = static_cast<double>(sorted[(n * 50 + 99) / 100 - 1]) / 1e6;
    o.p95_ms = static_cast<double>(sorted[(n * 95 + 99) / 100 - 1]) / 1e6;
    o.p99_ms = static_cast<double>(sorted[(n * 99 + 99) / 100 - 1]) / 1e6;
    o.p99_9_ms = static_cast<double>(sorted[(n * 999 + 999) / 1000 - 1]) / 1e6;
    const size_t k1 = (n + 99) / 100;
    const size_t k01 = (n + 999) / 1000;
    double sum1 = 0.0;
    for (size_t i = n - k1; i < n; ++i) {
        sum1 += static_cast<double>(sorted[i]) / 1e6;
    }
    double sum01 = 0.0;
    for (size_t i = n - k01; i < n; ++i) {
        sum01 += static_cast<double>(sorted[i]) / 1e6;
    }
    o.low_1pct_ms = sum1 / static_cast<double>(k1);
    o.low_0_1pct_ms = sum01 / static_cast<double>(k01);
    return o;
}

void test_synthetic_precision_and_stutter() {
    constexpr size_t kFrames = 100000;
    std::vector<uint64_t> samples;
    samples.reserve(kFrames);
    uint64_t rng = 0x170cafe123456789ULL;
    auto next_u64 = [&]() -> uint64_t {
        rng ^= rng << 13;
        rng ^= rng >> 7;
        rng ^= rng << 17;
        return rng;
    };
    void* hist = l170_pacing_hist_create();
    check(hist != nullptr, "hist create");
    for (size_t i = 0; i < kFrames; ++i) {
        const uint64_t r = next_u64();
        uint64_t dt_ns = 8333000ULL + (r % 250000ULL);
        if (i % 1000 == 999) {
            dt_ns = 80000000ULL + (r % 140000000ULL);  // 0.1%: 80-220 ms spikes
        } else if (i % 100 == 99) {
            dt_ns = 25000000ULL + (r % 30000000ULL);   // 1%: 25-55 ms micro-stutters
        } else if (i % 10 == 0) {
            dt_ns = 16667000ULL + (r % 500000ULL);     // 60Hz jitter
        }
        samples.push_back(dt_ns);
        l170_pacing_hist_record_ns(hist, dt_ns);
    }
    L170PacingSummary s{};
    check(l170_pacing_hist_summary(hist, &s) == 1, "hist summary");
    check_summary_finite(s);
    const ExactOracle o = compute_oracle(samples);
    check(s.sample_count == kFrames, "sample_count matches");
    check(std::abs(s.p99_ms - o.p99_ms) < 0.05, "p99 error < 0.05 ms");
    check(std::abs(s.p99_9_ms - o.p99_9_ms) < 0.05, "p99_9 error < 0.05 ms");
    check(std::abs(s.low_1pct_frame_ms - o.low_1pct_ms) < 0.05, "low_1pct error < 0.05 ms");
    check(std::abs(s.low_0_1pct_frame_ms - o.low_0_1pct_ms) < 0.05, "low_0_1pct error < 0.05 ms");
    check(s.stutter_over_16_7ms == o.stutter_16_7, "stutter_over_16_7ms exact");
    check(s.stutter_over_33_3ms == o.stutter_33_3, "stutter_over_33_3ms exact");
    check(s.stutter_over_50ms == o.stutter_50, "stutter_over_50ms exact");
    check(s.stutter_over_100ms == o.stutter_100, "stutter_over_100ms exact");
    check(s.hang_over_1000ms == o.hang_1000, "hang_over_1000ms exact");
    check(s.consecutive_delta_over_8ms == o.delta_8, "consecutive_delta_over_8ms exact");
    check(s.consecutive_delta_over_16ms == o.delta_16, "consecutive_delta_over_16ms exact");
    std::printf(
        "synthetic_100k: p99_err=%.6fms p99_9_err=%.6fms low1_err=%.6fms low01_err=%.6fms\n",
        std::abs(s.p99_ms - o.p99_ms), std::abs(s.p99_9_ms - o.p99_9_ms),
        std::abs(s.low_1pct_frame_ms - o.low_1pct_ms),
        std::abs(s.low_0_1pct_frame_ms - o.low_0_1pct_ms));
    l170_pacing_hist_destroy(hist);
}

void test_rollbacks_hangs_and_long_accumulation() {
    void* hist = l170_pacing_hist_create();
    check(hist != nullptr, "hist create for rollback test");
    const uint64_t base = 50000000000ULL;
    // Inject 3 clock rollbacks: -1 ns, -1 ms, -10 s
    check(l170_pacing_hist_record_span(hist, base, base - 1ULL) == 0ULL, "rollback -1ns");
    check(l170_pacing_hist_record_span(hist, base, base - 1000000ULL) == 0ULL, "rollback -1ms");
    check(l170_pacing_hist_record_span(hist, base, base - 10000000000ULL) == 0ULL, "rollback -10s");
    // Inject 10 s hang (in HDR region 2) and 20 s hang (in overflow bucket 3)
    const uint64_t hang_10s = 10000000000ULL;
    const uint64_t hang_20s = 20000000000ULL;
    l170_pacing_hist_record_ns(hist, hang_10s);
    l170_pacing_hist_record_ns(hist, hang_20s);
    // Mix with 1,000,000 regular 120Hz frames (8,333,333 ns)
    constexpr uint64_t kRegularFrames = 1000000ULL;
    constexpr uint64_t kRegularNs = 8333333ULL;
    for (uint64_t i = 0; i < kRegularFrames; ++i) {
        l170_pacing_hist_record_ns(hist, kRegularNs);
    }
    L170PacingSummary s{};
    check(l170_pacing_hist_summary(hist, &s) == 1, "summary after rollback+hang");
    check_summary_finite(s);
    const uint64_t expected_n = 3ULL + 2ULL + kRegularFrames;
    check(s.sample_count == expected_n, "sample_count matches total");
    check(s.rollback_count == 3ULL, "rollback_count == 3");
    check(s.hang_over_1000ms == 2ULL, "hang_over_1000ms == 2");
    check(s.overflow_bucket_count == 1ULL, "overflow_bucket_count == 1");
    check(s.max_ms <= 20000.0 && s.max_ms == 20000.0, "max_ms == 20000.0 without wrap");
    check(s.min_ms == 0.0, "min_ms == 0.0 from clamped rollbacks");
    const long double exact_total_ns = static_cast<long double>(hang_10s) +
                                       static_cast<long double>(hang_20s) +
                                       static_cast<long double>(kRegularFrames) * kRegularNs;
    const double exact_mean_ms =
        static_cast<double>(exact_total_ns / static_cast<long double>(expected_n) / 1e6L);
    const double mean_err = std::abs(s.mean_ms - exact_mean_ms);
    check(mean_err < 1e-9, "128-bit mean error < 1e-9 ms");
    std::printf("rollback_hang_1m: rollbacks=%llu hangs=%llu max_ms=%.3f mean_err=%.3e ms\n",
                (unsigned long long)s.rollback_count, (unsigned long long)s.hang_over_1000ms,
                s.max_ms, mean_err);
    l170_pacing_hist_reset(hist);
    check(l170_pacing_hist_summary(hist, &s) == 1 && s.sample_count == 0 && s.rollback_count == 0,
          "reset clears histogram");
    check(l170_pacing_hist_summary(nullptr, &s) == 0, "null hist rejected");
    check(l170_pacing_hist_summary(hist, nullptr) == 0, "null out rejected");
    l170_pacing_hist_destroy(hist);
}

}  // namespace

int main() {
    test_telemetry_finiteness();
    test_qpc_and_u128_helpers();
    test_synthetic_precision_and_stutter();
    test_rollbacks_hangs_and_long_accumulation();
    std::printf("L170_PACING_SELFTEST_PASS\n");
    return 0;
}
