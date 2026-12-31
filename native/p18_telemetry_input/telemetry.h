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
#define P18_ACTION_FOCUS_RESET 5u
#define P18_FOCUS_LOSS_DEACTIVATE 1u
#define P18_FOCUS_LOSS_KILLFOCUS 2u
#define P18_FOCUS_LOSS_CAPTURECHANGED 3u
#define P18_FOCUS_LOSS_CANCELMODE 4u
#define P18_FOCUS_LOSS_ROUTE_FALLBACK 5u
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
P18_PERF int p18_on_focus_lost(void* queue, void* window, uint64_t at_ns, uint32_t reason);
P18_PERF int p18_handle_window_focus_msg(
    void* queue, void* window, uint32_t msg, uintptr_t wparam, uint64_t at_ns);
P18_PERF int p18_set_logical_key_state(void* queue, uint32_t slot, int pressed, uint64_t at_ns);
P18_PERF uint64_t p18_logical_key_mask(void* queue);
P18_PERF uint64_t p18_focus_epoch(void* queue);
P18_PERF int p18_clip_cursor_owned(void* queue, void* window, int enable);
#ifdef __cplusplus
}
#endif
#include "l170_macro_witness.h"
