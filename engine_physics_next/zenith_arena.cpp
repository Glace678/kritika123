// 【模块职责】将双人练习时间轴显式接入原生客户端动态库；提供单写房间、历史、重算和释放接口。
// 【上游入口与下游输出】宿主通过 cdecl 创建或销毁句柄，提交本地输入，按帧号读取 DUL1 小端状态。
// 【线程模型与不变量】只在建房时分配，一次调用期间临时恢复标准浮点控制字，离开时还原宿主线程现场。
// 【安全修改指南（供人类与轻量 AI 阅读）】向量后端必须显式可用，不可把失败或标量回退当作向量成功。
#include "zenith_bridge.h"
#include <cfenv>
#include <cstdlib>
#include <new>
#if defined(__SSE2__)
#include <xmmintrin.h>
#endif
#if defined(__GNUC__) && !defined(__clang__)
#pragma GCC optimize("no-tree-vectorize")
#endif
#include "../zenith/physics/arena.hpp"

struct KpuDuel
{
    zenith::duel::Arena room;
};

namespace
{
class ControlWord
{
#if defined(__SSE2__)
    unsigned previous = _mm_getcsr();
#else
    std::fenv_t previous{};
#endif

public:
    ControlWord()
    {
#if defined(__SSE2__)
        _mm_setcsr(0x1f80);
#else
        std::fegetenv(&previous);
        std::fesetenv(FE_DFL_ENV);
#endif
    }

    ~ControlWord()
    {
#if defined(__SSE2__)
        _mm_setcsr(previous);
#else
        std::fesetenv(&previous);
#endif
    }
};
} // namespace

extern "C" uint32_t kpu_duel_backends(void)
{
    uint32_t mask = 0;
    for (unsigned mode = 0; mode < 3; ++mode)
    {
        if (zenith::duel::supported(mode))
        {
            mask |= 1u << mode;
        }
    }
    return mask;
}

extern "C" KpuDuel *kpu_duel_create(uint64_t first, uint64_t second, uint32_t mode)
{
    if (!first || !second || first > INT64_MAX || second > INT64_MAX || first == second)
    {
        return nullptr;
    }
    if (!zenith::duel::supported(mode))
    {
        return nullptr;
    }
    void *storage = std::malloc(sizeof(KpuDuel));
    if (!storage)
    {
        return nullptr;
    }
    return new (storage) KpuDuel{zenith::duel::Arena(first, second, mode)};
}

extern "C" int kpu_duel_step(KpuDuel *duel, uint32_t first, uint32_t second)
{
    const ControlWord ieee;
    return duel && duel->room.advance(first, second);
}

extern "C" int kpu_duel_correct(KpuDuel *duel, uint64_t tick, uint64_t uid, uint32_t input)
{
    const ControlWord ieee;
    return duel && duel->room.correct(tick, uid, input);
}

extern "C" uint32_t kpu_duel_history(KpuDuel *duel, uint64_t tick, uint8_t *dst, uint32_t bytes)
{
    if (!duel)
    {
        return 0;
    }
    return duel->room.history(tick, dst, bytes);
}

extern "C" void kpu_duel_release(KpuDuel *duel)
{
    if (duel)
    {
        duel->~KpuDuel();
        std::free(duel);
    }
}
