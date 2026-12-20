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
#include "../zenith/physics/duel_recorder.hpp"
#include "../zenith/physics/duel_playback.hpp"

struct KpuDuel
{
    zenith::duel::Arena room;
    std::unique_ptr<zenith::duel::FlightRecorder> recorder{};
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
    if (!duel || !duel->room.advance(first, second))
    {
        return 0;
    }
    if (duel->recorder)
    {
        duel->recorder->publish(duel->room, 0);
    }
    return 1;
}

extern "C" int kpu_duel_correct(KpuDuel *duel, uint64_t tick, uint64_t uid, uint32_t input)
{
    const ControlWord ieee;
    if (!duel || !duel->room.correct(tick, uid, input))
    {
        return 0;
    }
    if (duel->recorder)
    {
        duel->recorder->publish(duel->room, unsigned(tick));
    }
    return 1;
}

extern "C" uint32_t kpu_duel_history(KpuDuel *duel, uint64_t tick, uint8_t *dst, uint32_t bytes)
{
    if (!duel)
    {
        return 0;
    }
    return duel->room.history(tick, dst, bytes);
}

#if !defined(_WIN32)
namespace
{
void relativeToCaster(const zenith::duel::Frame &frame, unsigned seat, double *xyz)
{
    const auto &source = seat == 0 ? frame.left : frame.right;
    const auto &target = seat == 0 ? frame.right : frame.left;
    xyz[0] = target.x - source.x;
    xyz[1] = target.y - source.y;
    xyz[2] = target.z - source.z;
}
} // namespace

extern "C" int kpu_duel_strike_span(const KpuDuel *duel, uint32_t seat, uint32_t age, KpuDuelSpan *out)
{
    const ControlWord ieee;
    zenith::duel::Frame pair[2];
    if (!duel || !out || !duel->room.castSegment(seat, age, pair))
    {
        return 0;
    }
    KpuDuelSpan view{};
    view.first_tick = pair[0].tick;
    view.last_tick = pair[1].tick;
    relativeToCaster(pair[0], seat, view.relative_from);
    relativeToCaster(pair[1], seat, view.relative_to);
    const auto span = zenith::duel::measureOverlap(pair[0], pair[1]);
    view.time[0] = span.lo;
    view.time[1] = span.hi;
    view.time[2] = span.at;
    const auto &target = seat == 0 ? pair[1].right : pair[1].left;
    view.flags = static_cast<unsigned>(span.vertical)
        | (static_cast<unsigned>(span.matched) << 1) | (static_cast<unsigned>(target.protectedNow()) << 2);
    *out = view;
    return 1;
}
#endif

extern "C" void kpu_duel_release(KpuDuel *duel)
{
    if (duel)
    {
        duel->~KpuDuel();
        std::free(duel);
    }
}

extern "C" uint32_t kpu_duel_record_bytes(void)
{
    return sizeof(zenith::duel::FlightRecorder);
}

extern "C" int kpu_duel_record(KpuDuel *duel)
{
    if (!duel || duel->recorder)
    {
        return 0;
    }
    using zenith::duel::FlightRecorder;
    auto next = std::unique_ptr<FlightRecorder>(new (std::nothrow) FlightRecorder{});
    if (!next || !next->bind(duel->room))
    {
        return 0;
    }
    duel->recorder = std::move(next);
    return 1;
}

extern "C" uint32_t kpu_duel_clip(const KpuDuel *duel, uint32_t count, uint8_t *dst, uint32_t bytes)
{
    if (!duel || !duel->recorder)
    {
        return 0;
    }
    return duel->recorder->copy(count, dst, bytes);
}

extern "C" uint32_t kpu_duel_play(const uint8_t *src, uint32_t bytes, uint32_t mode,
                                   uint8_t *dst, uint32_t capacity)
{
    if (!zenith::duel::supported(mode))
    {
        return 0;
    }
    const ControlWord ieee;
    return zenith::duel::ReplayReader(mode, src, bytes).playback(dst, capacity);
}

#if defined(__linux__)
extern "C" int kpu_duel_hit_bounds(double *values, uint32_t count)
{
    if (!values || count != 2)
    {
        return 0;
    }
    values[0] = zenith::duel::HitRadius;
    values[1] = zenith::duel::HitHalfHeight;
    return 1;
}
#endif
