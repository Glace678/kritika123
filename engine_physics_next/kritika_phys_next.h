// 【模块职责】暴露旧代自有物理核的 C/C++ 公共头。
// 【上游入口与下游输出】应用侧包含此头取得整数类型和 kritika_phys_next_declarations.h 的布局。
// 【线程模型与不变量】C++ 通过 extern C 保持调用链接，禁止不协调地改类型宽度。
// 【安全修改指南（供人类与轻量 AI 阅读）】改 ABI 必须同时以 C 和 C++ 语法检查并验证 ctypes/FFM 绑定。
#ifndef KRITIKA_PHYS_NEXT_H
#define KRITIKA_PHYS_NEXT_H
#include <stdint.h>
#include <stddef.h>
#ifdef __cplusplus
extern "C"
{
#include "kritika_phys_next_declarations.h"
}
#else
#include "kritika_phys_next_declarations.h"
#endif
#endif
