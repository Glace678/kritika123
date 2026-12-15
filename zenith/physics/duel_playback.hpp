// 【模块职责】将只读练习片段复算为每帧完整状态，损坏、丢帧、后端不支持或任一校验失配则拒绝发布。
// 【上游入口与下游输出】kpu_duel_play 创建临时时间轴并回收；解码仅输出 DUL1 状态，不导出可变房间句柄。
// 【线程模型与不变量】一次读取只依赖调用方承诺不改写的片段。失败时不写目标缓冲区。
// 【安全修改指南（供人类与轻量 AI 阅读）】回放只供本地显示，不能将快照视为上游已认证输入或在重演中结算。
#pragma once
#include "duel_packet.hpp"

namespace zenith::duel
{
class ReplayReader
{
    using Byte = clip::Byte;
    Arena arena;
    clip::Layout plan{};
    const Byte *start = nullptr;

    bool initialize(const Byte *source)
    {
        auto &root = arena.slot(plan.base);
        for (unsigned i = 0; i < plan.history; ++i)
        {
            const auto tick = plan.base + i;
            auto &state = arena.slot(tick);
            if (!clip::Decoder{source + i * frameBytes}.decode(state, tick))
            {
                return false;
            }
            if (root.left.uid != state.left.uid || root.right.uid != state.right.uid)
            {
                return false;
            }
            arena.current = tick;
        }
        if (!plan.base)
        {
            Frame initial{};
            initial.left.uid = root.left.uid;
            initial.right.uid = root.right.uid;
            initial.left.x = -.65;
            initial.right.x = .65;
            clip::State expected;
            Snapshot{expected.data()}.write(initial);
            return std::memcmp(expected.data(), source, frameBytes) == 0;
        }
        return true;
    }

    bool compute(const Byte *source, Byte *states)
    {
        clip::State scratch;
        for (unsigned i = 0; i < plan.warm + plan.count; ++i)
        {
            const auto *row = source + i * clip::record;
            if (!arena.advance(clip::load(row), clip::load(row + 4)))
            {
                return false;
            }
            Byte *dst = i < plan.warm ? scratch.data() : states + (i - plan.warm) * frameBytes;
            const unsigned wrote = arena.history(arena.current, dst, frameBytes);
            if (wrote != frameBytes || clip::crc(dst, frameBytes) != clip::load(row + 8))
            {
                return false;
            }
        }
        return arena.current == plan.last;
    }

public:
    ReplayReader(unsigned mode, const Byte *data, unsigned size) : arena(1, 2, mode)
    {
        if (plan.open(data, size))
        {
            start = data + clip::header;
        }
    }

    unsigned playback(Byte *destination, unsigned capacity)
    {
        if (!destination || !start || plan.count * frameBytes > capacity)
        {
            return 0;
        }
        if (!initialize(start))
        {
            return 0;
        }
        const unsigned length = plan.count * frameBytes;
        auto frames = std::unique_ptr<Byte[]>(new (std::nothrow) Byte[length]);
        if (!frames || !compute(start + plan.history * frameBytes, frames.get()))
        {
            return 0;
        }
        std::memcpy(destination, frames.get(), length);
        return length;
    }
};
} // namespace zenith::duel
