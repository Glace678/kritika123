// 【模块职责】定义 Ultra 物理核的公开 C 入口包装。
// 【上游入口与下游输出】由本地应用包含，向 C 与 C++ 公开 ultra_declarations.h 声明。
// 【线程模型与不变量】链接语言必须稳定，调用者不能混用不同版本的布局。
// 【安全修改指南（供人类与轻量 AI 阅读）】改导出前验证 C/C++ 包含和 Python/Java 绑定的 ABI。
#pragma once
#include <stdint.h>
#include <stddef.h>
#ifdef __cplusplus
extern "C"
{
#include "ultra_declarations.h"
}
#else
#include "ultra_declarations.h"
#endif
