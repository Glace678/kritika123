// 【模块职责】在单个自有练习时间轴上并发读取正在更新的片段，验证读者看不到修正一半的帧。
// 【上游入口与下游输出】独立回归工具链接正式 C 入口，主线程写入，两名读者即时复演，返回读写计数。
// 【线程模型与不变量】只在分段边界同步，段内记录与读取并发。忙碌时拒绝但必须完整保留目标缓冲。
// 【安全修改指南（供人类与轻量 AI 阅读）】不得将未获得快照当成一次成功；段末静止时两个读者必须全部成功。
#include "zenith_bridge.h"
#include <algorithm>
#include <array>
#include <barrier>
#include <cstdint>
#include <cstdlib>
#include <iostream>
#include <thread>

namespace
{
constexpr unsigned rounds = 24;
constexpr unsigned span = 1200;
constexpr unsigned samples = 96;
constexpr unsigned prefix = 600;

void require(bool condition)
{
    if (!condition)
    {
        std::cerr << "practice capture is inconsistent\n";
        std::abort();
    }
}

std::uint64_t stamp(const std::uint8_t *raw)
{
    std::uint64_t result{};
    for (unsigned i = 0; i < 8; ++i)
    {
        result |= std::uint64_t(raw[4 + i]) << (8 * i);
    }
    return result;
}

struct Reader
{
    std::array<std::uint8_t, 15652> packet{};
    std::array<std::uint8_t, 304 * 600> states{};
    unsigned accepted{};
    unsigned busy{};
    unsigned stable{};
    unsigned checked{};
    unsigned concurrent{};

    bool attempt(KpuDuel *room, unsigned count, unsigned low, unsigned high)
    {
        packet.fill(0xa7);
        const unsigned size = kpu_duel_clip(room, count, packet.data(), unsigned(packet.size()));
        if (!size)
        {
            require(std::all_of(packet.begin(), packet.end(), [](auto value) {
                return value == 0xa7;
            }));
            return false;
        }
        const auto length = kpu_duel_play(packet.data(), size, 0, states.data(), unsigned(states.size()));
        require(length == count * 304);
        const auto last = stamp(states.data() + length - 304);
        require(last >= low && last <= high);
        if (last > low && last < high)
        {
            ++concurrent;
        }
        for (unsigned i = 0; i < count; ++i)
        {
            const auto *frame = states.data() + i * 304;
            require(stamp(frame) == last + 1 + i - count);
            require(frame[0] == 'D' && frame[1] == 'U' && frame[2] == 'L' && frame[3] == '1');
        }
        checked += count;
        return true;
    }

    void run(KpuDuel *room, std::barrier<> &gate)
    {
        for (unsigned i = 0; i < rounds; ++i)
        {
            const unsigned low = prefix + i * span;
            const unsigned high = low + span;
            gate.arrive_and_wait();
            for (unsigned j = 0; j < samples; ++j)
            {
                const unsigned count = j % 5 ? 1 + j % 31 : 600;
                if (attempt(room, count, low, high))
                {
                    ++accepted;
                }
                else
                {
                    ++busy;
                }
            }
            gate.arrive_and_wait();
            require(attempt(room, 600, high, high));
            ++stable;
            gate.arrive_and_wait();
        }
    }
};

unsigned update(KpuDuel *room, std::barrier<> &gate)
{
    unsigned revisions = 0;
    for (unsigned round = 0; round < rounds; ++round)
    {
        gate.arrive_and_wait();
        for (unsigned i = 1; i <= span; ++i)
        {
            const unsigned tick = prefix + span * round + i;
            const auto a = (tick % 3) | (tick % 53 == 0 ? 16U : 0U) | (300U << 8);
            const auto b = ((tick % 3) << 2) | (tick % 37 == 0 ? 32U : 0U);
            require(kpu_duel_step(room, a, b));
            if (tick % 7 == 0)
            {
                require(kpu_duel_correct(room, tick - 9, 901, (tick % 3) << 2));
                ++revisions;
            }
        }
        gate.arrive_and_wait();
        gate.arrive_and_wait();
    }
    return revisions;
}
} // namespace

int main()
{
    auto *room = kpu_duel_create(901, 902, 0);
    require(room && kpu_duel_record(room));
    for (unsigned i = 0; i < prefix; ++i)
    {
        require(kpu_duel_step(room, 0, 0));
    }
    std::barrier gate(3);
    Reader a;
    Reader b;
    std::thread first([&] {
        a.run(room, gate);
    });
    std::thread second([&] {
        b.run(room, gate);
    });
    const unsigned revisions = update(room, gate);
    first.join();
    second.join();
    kpu_duel_release(room);
    require(a.stable == rounds && b.stable == rounds);
    require(a.busy + b.busy + a.accepted + b.accepted == 2 * rounds * samples);
    std::cout << "{\"accepted\":" << a.accepted + b.accepted << ",\"busy\":" << a.busy + b.busy;
    std::cout << ",\"stable\":" << a.stable + b.stable << ",\"frames\":" << a.checked + b.checked;
    std::cout << ",\"mid_update\":" << a.concurrent + b.concurrent << ",\"revisions\":" << revisions << "}\n";
}
