// 【职责】实现固定内存分段线性与 HDR 混合帧节奏直方图、微卡顿统计与单调时钟 C ABI。
// 【上下游】被 libp18_telemetry_input.so / pacing-witness / l170-pacing-selftest 链接使用。
// 【不变量】12,737 固定桶热路径 0 堆分配；全部计数器饱和加；128 位整数累加纳秒零漂移。
// 【修改指南】修改分桶拓扑或分位算法后，须通过 l170-pacing-selftest 的 P99.9 误差与溢出验收。
#include "l170_pacing_histogram.h"

#include <algorithm>
#include <array>
#include <cmath>
#include <cstddef>
#include <cstdint>
#include <limits>
#include <new>

#include "l170_monotonic_clock.h"

namespace {

constexpr uint64_t kRegion0EndNs = 64000000ULL;
constexpr uint64_t kRegion0StepNs = 10000ULL;
constexpr size_t kRegion0Count = 6400;

constexpr uint64_t kRegion1EndNs = 256000000ULL;
constexpr uint64_t kRegion1StepNs = 40000ULL;
constexpr size_t kRegion1Count = 4800;

constexpr uint64_t kRegion2EndNs = 16384000000ULL;
constexpr size_t kRegion2Octaves = 6;
constexpr size_t kRegion2SubBuckets = 256;
constexpr size_t kRegion2Count = kRegion2Octaves * kRegion2SubBuckets;

constexpr size_t kRegion1Offset = kRegion0Count;
constexpr size_t kRegion2Offset = kRegion1Offset + kRegion1Count;
constexpr size_t kOverflowIndex = kRegion2Offset + kRegion2Count;
constexpr size_t kTotalBuckets = kOverflowIndex + 1;

static_assert(kTotalBuckets == 12737, "L170 histogram must have exactly 12,737 buckets");

struct L170PacingHistogram {
    std::array<uint64_t, kTotalBuckets> buckets{};
    L170Uint128 total_ns{0, 0};
    L170Uint128 overflow_sum_ns{0, 0};
    uint64_t sample_count = 0;
    uint64_t rollback_count = 0;
    uint64_t overflow_bucket_count = 0;
    uint64_t saturated_count = 0;
    uint64_t min_ns = std::numeric_limits<uint64_t>::max();
    uint64_t max_ns = 0;
    uint64_t prev_dt_ns = 0;
    bool has_prev_dt = false;
    uint64_t stutter_over_16_7ms = 0;
    uint64_t stutter_over_33_3ms = 0;
    uint64_t stutter_over_50ms = 0;
    uint64_t stutter_over_100ms = 0;
    uint64_t hang_over_1000ms = 0;
    uint64_t consecutive_delta_over_8ms = 0;
    uint64_t consecutive_delta_over_16ms = 0;
};

void sat_inc(uint64_t& counter, uint64_t& saturated_count) {
    if (counter < std::numeric_limits<uint64_t>::max()) {
        ++counter;
        return;
    }
    if (saturated_count < std::numeric_limits<uint64_t>::max()) {
        ++saturated_count;
    }
}

size_t bucket_index_for_ns(uint64_t dt_ns) {
    if (dt_ns < kRegion0EndNs) {
        return static_cast<size_t>(dt_ns / kRegion0StepNs);
    }
    if (dt_ns < kRegion1EndNs) {
        return kRegion1Offset + static_cast<size_t>((dt_ns - kRegion0EndNs) / kRegion1StepNs);
    }
    if (dt_ns >= kRegion2EndNs) {
        return kOverflowIndex;
    }
    for (size_t octave = 0; octave < kRegion2Octaves; ++octave) {
        const uint64_t base_ns = kRegion1EndNs << octave;
        const uint64_t upper_ns = base_ns << 1;
        if (dt_ns < upper_ns) {
            const uint64_t step_ns = 1000000ULL << octave;
            const size_t sub = static_cast<size_t>((dt_ns - base_ns) / step_ns);
            return kRegion2Offset + octave * kRegion2SubBuckets + sub;
        }
    }
    return kOverflowIndex;
}

double bucket_rep_ms(const L170PacingHistogram& h, size_t idx) {
    uint64_t mid_ns = 0;
    if (idx < kRegion1Offset) {
        mid_ns = static_cast<uint64_t>(idx) * kRegion0StepNs + (kRegion0StepNs / 2ULL);
    } else if (idx < kRegion2Offset) {
        const uint64_t j = static_cast<uint64_t>(idx - kRegion1Offset);
        mid_ns = kRegion0EndNs + j * kRegion1StepNs + (kRegion1StepNs / 2ULL);
    } else if (idx < kOverflowIndex) {
        const size_t rel = idx - kRegion2Offset;
        const size_t octave = rel / kRegion2SubBuckets;
        const uint64_t sub = static_cast<uint64_t>(rel % kRegion2SubBuckets);
        const uint64_t base_ns = kRegion1EndNs << octave;
        const uint64_t step_ns = 1000000ULL << octave;
        mid_ns = base_ns + sub * step_ns + (step_ns / 2ULL);
    } else {
        if (h.overflow_bucket_count > 0) {
            const double mean_ms =
                l170_u128_to_double_ms(h.overflow_sum_ns) / static_cast<double>(h.overflow_bucket_count);
            return std::clamp(mean_ms, static_cast<double>(h.min_ns) / 1e6,
                              static_cast<double>(h.max_ns) / 1e6);
        }
        return static_cast<double>(h.max_ns) / 1e6;
    }
    const uint64_t clamped_ns = std::clamp(mid_ns, h.min_ns, h.max_ns);
    return static_cast<double>(clamped_ns) / 1e6;
}

uint64_t ceil_ratio_rank(uint64_t n, uint64_t num, uint64_t den) {
    if (n == 0) {
        return 0;
    }
    const uint64_t q = n / den;
    const uint64_t r = n % den;
    const uint64_t rank = q * num + (r * num + den - 1ULL) / den;
    return std::clamp<uint64_t>(rank, 1, n);
}

double quantile_by_ratio(const L170PacingHistogram& h, uint64_t num, uint64_t den) {
    const uint64_t target = ceil_ratio_rank(h.sample_count, num, den);
    uint64_t acc = 0;
    for (size_t i = 0; i < kTotalBuckets; ++i) {
        const uint64_t c = h.buckets[i];
        if (c == 0) {
            continue;
        }
        if (c >= target - acc) {
            return bucket_rep_ms(h, i);
        }
        acc += c;
    }
    return static_cast<double>(h.max_ns) / 1e6;
}

double low_tail_mean_ms(const L170PacingHistogram& h, uint64_t num, uint64_t den) {
    const uint64_t target = ceil_ratio_rank(h.sample_count, num, den);
    if (target == 0) {
        return 0.0;
    }
    uint64_t remaining = target;
    double weighted_sum_ms = 0.0;
    for (size_t i = kTotalBuckets; i > 0 && remaining > 0; --i) {
        const size_t idx = i - 1;
        const uint64_t c = h.buckets[idx];
        if (c == 0) {
            continue;
        }
        const uint64_t take = std::min(remaining, c);
        weighted_sum_ms += static_cast<double>(take) * bucket_rep_ms(h, idx);
        remaining -= take;
    }
    const uint64_t counted = target - remaining;
    if (counted == 0) {
        return 0.0;
    }
    return weighted_sum_ms / static_cast<double>(counted);
}

double safe_fps_from_ms(double frame_ms) {
    if (!(frame_ms > 0.0) || !std::isfinite(frame_ms)) {
        return 0.0;
    }
    const double fps = 1000.0 / frame_ms;
    return std::isfinite(fps) ? fps : 0.0;
}

void update_stutter_counters(L170PacingHistogram& h, uint64_t dt_ns) {
    if (dt_ns > static_cast<uint64_t>(L170_STUTTER_16_7MS_NS)) {
        sat_inc(h.stutter_over_16_7ms, h.saturated_count);
    }
    if (dt_ns > static_cast<uint64_t>(L170_STUTTER_33_3MS_NS)) {
        sat_inc(h.stutter_over_33_3ms, h.saturated_count);
    }
    if (dt_ns > static_cast<uint64_t>(L170_STUTTER_50MS_NS)) {
        sat_inc(h.stutter_over_50ms, h.saturated_count);
    }
    if (dt_ns > static_cast<uint64_t>(L170_STUTTER_100MS_NS)) {
        sat_inc(h.stutter_over_100ms, h.saturated_count);
    }
    if (dt_ns > static_cast<uint64_t>(L170_HANG_1000MS_NS)) {
        sat_inc(h.hang_over_1000ms, h.saturated_count);
    }
    if (h.has_prev_dt) {
        const uint64_t jump_ns = (dt_ns >= h.prev_dt_ns) ? (dt_ns - h.prev_dt_ns)
                                                         : (h.prev_dt_ns - dt_ns);
        if (jump_ns > static_cast<uint64_t>(L170_DELTA_8MS_NS)) {
            sat_inc(h.consecutive_delta_over_8ms, h.saturated_count);
        }
        if (jump_ns > static_cast<uint64_t>(L170_DELTA_16MS_NS)) {
            sat_inc(h.consecutive_delta_over_16ms, h.saturated_count);
        }
    }
    h.prev_dt_ns = dt_ns;
    h.has_prev_dt = true;
}

}  // namespace

extern "C" uint64_t l170_monotonic_now_ns(void) { return l170_monotonic_now_ns_impl(); }

extern "C" uint64_t l170_monotonic_delta_ns(uint64_t prev_ns,
                                            uint64_t curr_ns,
                                            uint64_t* rollback_count) {
    return l170_monotonic_delta_ns_impl(prev_ns, curr_ns, rollback_count);
}

extern "C" void* l170_pacing_hist_create(void) { return new (std::nothrow) L170PacingHistogram(); }

extern "C" void l170_pacing_hist_destroy(void* hist) {
    delete static_cast<L170PacingHistogram*>(hist);
}

extern "C" void l170_pacing_hist_reset(void* hist) {
    if (!hist) {
        return;
    }
    auto& h = *static_cast<L170PacingHistogram*>(hist);
    h.buckets.fill(0);
    h.total_ns = {0, 0};
    h.overflow_sum_ns = {0, 0};
    h.sample_count = 0;
    h.rollback_count = 0;
    h.overflow_bucket_count = 0;
    h.saturated_count = 0;
    h.min_ns = std::numeric_limits<uint64_t>::max();
    h.max_ns = 0;
    h.prev_dt_ns = 0;
    h.has_prev_dt = false;
    h.stutter_over_16_7ms = 0;
    h.stutter_over_33_3ms = 0;
    h.stutter_over_50ms = 0;
    h.stutter_over_100ms = 0;
    h.hang_over_1000ms = 0;
    h.consecutive_delta_over_8ms = 0;
    h.consecutive_delta_over_16ms = 0;
}

extern "C" void l170_pacing_hist_record_ns(void* hist, uint64_t dt_ns) {
    if (!hist) {
        return;
    }
    auto& h = *static_cast<L170PacingHistogram*>(hist);
    const size_t idx = bucket_index_for_ns(dt_ns);
    sat_inc(h.buckets[idx], h.saturated_count);
    sat_inc(h.sample_count, h.saturated_count);
    h.total_ns = l170_u128_add_u64(h.total_ns, dt_ns, &h.saturated_count);
    if (idx == kOverflowIndex) {
        sat_inc(h.overflow_bucket_count, h.saturated_count);
        h.overflow_sum_ns = l170_u128_add_u64(h.overflow_sum_ns, dt_ns, &h.saturated_count);
    }
    if (dt_ns < h.min_ns) {
        h.min_ns = dt_ns;
    }
    if (dt_ns > h.max_ns) {
        h.max_ns = dt_ns;
    }
    update_stutter_counters(h, dt_ns);
}

extern "C" uint64_t l170_pacing_hist_record_span(void* hist, uint64_t start_ns, uint64_t end_ns) {
    if (!hist) {
        return l170_monotonic_delta_ns_impl(start_ns, end_ns, nullptr);
    }
    auto& h = *static_cast<L170PacingHistogram*>(hist);
    const uint64_t before = h.rollback_count;
    const uint64_t dt_ns = l170_monotonic_delta_ns_impl(start_ns, end_ns, &h.rollback_count);
    if (end_ns < start_ns && before == std::numeric_limits<uint64_t>::max()) {
        sat_inc(h.saturated_count, h.saturated_count);
    }
    l170_pacing_hist_record_ns(hist, dt_ns);
    return dt_ns;
}

extern "C" int l170_pacing_hist_summary(const void* hist, L170PacingSummary* out) {
    if (!hist || !out) {
        return 0;
    }
    const auto& h = *static_cast<const L170PacingHistogram*>(hist);
    *out = L170PacingSummary{};
    out->sample_count = h.sample_count;
    out->rollback_count = h.rollback_count;
    out->overflow_bucket_count = h.overflow_bucket_count;
    out->saturated_count = h.saturated_count;
    out->stutter_over_16_7ms = h.stutter_over_16_7ms;
    out->stutter_over_33_3ms = h.stutter_over_33_3ms;
    out->stutter_over_50ms = h.stutter_over_50ms;
    out->stutter_over_100ms = h.stutter_over_100ms;
    out->hang_over_1000ms = h.hang_over_1000ms;
    out->consecutive_delta_over_8ms = h.consecutive_delta_over_8ms;
    out->consecutive_delta_over_16ms = h.consecutive_delta_over_16ms;
    if (h.sample_count == 0) {
        return 1;
    }
    out->min_ms = static_cast<double>(h.min_ns) / 1e6;
    out->max_ms = static_cast<double>(h.max_ns) / 1e6;
    out->mean_ms = l170_u128_to_double_ms(h.total_ns) / static_cast<double>(h.sample_count);
    out->p50_ms = quantile_by_ratio(h, 50, 100);
    out->p95_ms = quantile_by_ratio(h, 95, 100);
    out->p99_ms = quantile_by_ratio(h, 99, 100);
    out->p99_9_ms = quantile_by_ratio(h, 999, 1000);
    out->low_1pct_frame_ms = low_tail_mean_ms(h, 1, 100);
    out->low_1pct_fps = safe_fps_from_ms(out->low_1pct_frame_ms);
    out->low_0_1pct_frame_ms = low_tail_mean_ms(h, 1, 1000);
    out->low_0_1pct_fps = safe_fps_from_ms(out->low_0_1pct_frame_ms);
    return 1;
}
