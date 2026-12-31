// 【职责】只在本项目独立的 MSVC 调试 CRT 进程内计数分配、重分配和释放。
// 【入口】同一个千帧双工队列基准使用与 GNU 链接计数器相同的接口。
// 【不变量】观察回调不打印、不分配；已有 CRT 回调照常接收事件。
// 【验证】普通、对齐 C++ 和 C 运行库阳性对照必须全部命中；不推断内核或驱动的分配。
#ifndef _DEBUG
#error Build this isolated witness with the debug CRT (/MTd or /MDd).
#endif
#include <atomic>
#include <crtdbg.h>

namespace {
std::atomic_bool armed{};
std::atomic<unsigned long long> events{};
std::atomic<_CRT_ALLOC_HOOK> previous{};

int __cdecl observe(int kind, void* block, size_t bytes, int type, long request,
                    const unsigned char* file, int line) {
    if (armed.load(std::memory_order_relaxed) &&
        (kind == _HOOK_ALLOC || kind == _HOOK_REALLOC || kind == _HOOK_FREE)) {
        events.fetch_add(1, std::memory_order_relaxed);
    }
    const auto next = previous.load(std::memory_order_acquire);
    return next ? next(kind, block, bytes, type, request, file, line) : 1;
}
}  // namespace

extern "C" void p18_alloc_watch(int on) {
    if (on) {
        previous.store(_CrtGetAllocHook(), std::memory_order_release);
        _CrtSetAllocHook(observe);
        events.store(0);
        armed.store(true);
    } else {
        armed.store(false);
        _CrtSetAllocHook(previous.load(std::memory_order_acquire));
    }
}
extern "C" unsigned long long p18_alloc_events() { return events.load(); }
