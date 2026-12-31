/* 【职责】只传游戏动作类别/单调时间，不保存文本、扫描码或设备身份。
 * 【上下游】自有前景窗口→单生产者/单消费者；建议的等待只能作用于自有展示循环。
 * 【不变量】256 个环槽，满时按失败计数，保持旧动作顺序；不改变服务器技能或逻辑帧。
 * 【修改指南】不要注册后台输入、系统钩子或原游戏进程。缺少物理输入证据就保留未测。 */
#pragma once
#include <stdint.h>
#ifdef _WIN32
#define P18_PERF __declspec(dllexport)
#else
#define P18_PERF __attribute__((visibility("default")))
#endif
#ifdef __cplusplus
extern "C" {
#endif
typedef struct {
    uint64_t at_ns;
    uint32_t serial, action;
} P18Pulse;
P18_PERF void* p18_pulse_create(void);
P18_PERF void p18_pulse_destroy(void* queue);
P18_PERF int p18_pulse_push(void* queue, P18Pulse pulse);
P18_PERF int p18_pulse_pop(void* queue, P18Pulse* pulse);
P18_PERF uint64_t p18_pulse_drops(void* queue);
P18_PERF double p18_frame_wait_ms(double period_ms, double observed_cpu_ms, double safety_ms);
P18_PERF double p18_arrival_jitter(double previous_ms, double difference_ms);
P18_PERF int p18_bind_owned_foreground_mouse(void* queue, void* window);
P18_PERF int p18_route_owned_mouse(void* queue, void* window, void* raw_input, uint64_t at_ns);
#ifdef __cplusplus
}
#endif
#include "l170_macro_witness.h"
