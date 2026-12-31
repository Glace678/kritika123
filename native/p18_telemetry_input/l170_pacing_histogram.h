/* 【职责】声明 L170 单调时钟防回拨与分段线性/HDR 混合帧节奏直方图的独立 C ABI。
 * 【上下游】由 libp18_telemetry_input.so / p18_telemetry_{i686,x64}.dll 导出，供原生与外部宿主调用。
 * 【不变量】定长 POD 摘要结构、热路径 0 堆分配、0 无符号下溢、0 计数器溢出，不改变既有 p18_* 符号。
 * 【修改指南】新增字段须保持 C POD 兼容性；修改后验证 nm 导出符号与 l170-pacing-selftest。 */
#pragma once

#include <stdint.h>

#ifndef P18_PERF
#ifdef _WIN32
#define P18_PERF __declspec(dllexport)
#else
#define P18_PERF __attribute__((visibility("default")))
#endif
#endif

#ifdef __cplusplus
extern "C" {
#endif

enum {
    L170_STUTTER_16_7MS_NS = 16700000,
    L170_STUTTER_33_3MS_NS = 33300000,
    L170_STUTTER_50MS_NS = 50000000,
    L170_STUTTER_100MS_NS = 100000000,
    L170_HANG_1000MS_NS = 1000000000,
    L170_DELTA_8MS_NS = 8000000,
    L170_DELTA_16MS_NS = 16000000
};

typedef struct {
    uint64_t sample_count;
    uint64_t rollback_count;
    uint64_t overflow_bucket_count;
    uint64_t saturated_count;
    double min_ms;
    double max_ms;
    double mean_ms;
    double p50_ms;
    double p95_ms;
    double p99_ms;
    double p99_9_ms;
    double low_1pct_frame_ms;
    double low_1pct_fps;
    double low_0_1pct_frame_ms;
    double low_0_1pct_fps;
    uint64_t stutter_over_16_7ms;
    uint64_t stutter_over_33_3ms;
    uint64_t stutter_over_50ms;
    uint64_t stutter_over_100ms;
    uint64_t hang_over_1000ms;
    uint64_t consecutive_delta_over_8ms;
    uint64_t consecutive_delta_over_16ms;
} L170PacingSummary;

P18_PERF uint64_t l170_monotonic_now_ns(void);
P18_PERF uint64_t l170_monotonic_delta_ns(uint64_t prev_ns,
                                          uint64_t curr_ns,
                                          uint64_t* rollback_count);
P18_PERF void* l170_pacing_hist_create(void);
P18_PERF void l170_pacing_hist_destroy(void* hist);
P18_PERF void l170_pacing_hist_reset(void* hist);
P18_PERF void l170_pacing_hist_record_ns(void* hist, uint64_t dt_ns);
P18_PERF uint64_t l170_pacing_hist_record_span(void* hist, uint64_t start_ns, uint64_t end_ns);
P18_PERF int l170_pacing_hist_summary(const void* hist, L170PacingSummary* out);

#ifdef __cplusplus
}
#endif
