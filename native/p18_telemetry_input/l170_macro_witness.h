/* 【职责】定义内联 O(1) 硬件宏遥测见证器与链式 HMAC-SHA256 摘要 C ABI。
 * 【上下游】由 telemetry.h 引入，供自有前景窗口热路径采集与风控侧核验调用。
 * 【不变量】仅记录匿名动作槽与相对位移直方图，绝不采集文本、扫描码、原坐标或设备 ID。
 * 【修改指南】保持固定字段布局与向后兼容；热路径严禁堆分配、阻塞或拦截玩家输入。 */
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
    P18_WITNESS_VERSION = 1u,
    P18_WITNESS_SLOTS = 8u,
    P18_RISK_NONE = 0u,
    P18_RISK_LOW_IPI_VARIANCE = 1u << 0,
    P18_RISK_ZERO_JITTER_RUN = 1u << 1,
    P18_RISK_LINEAR_MOUSE_TRAJ = 1u << 2
};

typedef struct {
    uint32_t version;
    uint32_t risk_flags;
    uint64_t seq;
    uint8_t nonce[16];
    uint64_t window_start_ns;
    uint64_t window_end_ns;
    uint32_t action_samples;
    uint32_t motion_samples;
    uint32_t max_zero_jitter_run;
    uint32_t max_linear_run;
    uint32_t monotonic_anomaly_count;
    uint32_t reserved;
    double min_ipi_std_us;
    double min_dwell_std_us;
    double periodic_stability_ratio;
    double dir_entropy_bits;
    double step_entropy_bits;
    uint8_t prev_digest[32];
    uint8_t digest[32];
} P18WitnessEpoch;

P18_PERF void* p18_witness_create(const uint8_t nonce[16], const uint8_t key[32]);
P18_PERF void p18_witness_destroy(void* witness);
P18_PERF int p18_witness_attach_queue(void* queue, void* witness);
P18_PERF void p18_witness_record_action(void* witness, uint32_t action_slot, uint8_t is_press,
                                        uint64_t at_ns);
P18_PERF void p18_witness_record_mouse_delta(void* witness, int32_t dx, int32_t dy, uint64_t at_ns);
P18_PERF int p18_witness_seal_epoch(void* witness, P18WitnessEpoch* out_epoch);
P18_PERF int p18_witness_verify_epoch(const P18WitnessEpoch* epoch, const uint8_t prev_digest[32],
                                      const uint8_t key[32]);

#ifdef __cplusplus
}
#endif
