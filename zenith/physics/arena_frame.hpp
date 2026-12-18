// 【模块职责】双人练习室确定性积分的固定状态、指标与小端快照格式。
// 【上游入口与下游输出】房间状态存入环形历史，供回溯、修正和独立 Java 端逐字节核验。
// 【线程模型与不变量】内部对象不跨 ABI；序列化仅取显式字段，不拷贝编译器结构体填充。
// 【安全修改指南（供人类与轻量 AI 阅读）】标记、序号、初始值须与 DuelFrame 同步，变动后重新生成四路证据。
#pragma once
#include "portable_bits.hpp"
#include <algorithm>
#include <array>
#include <cstdint>
#include <limits>

#ifdef __FAST_MATH__
#error "Deterministic arena requires strict IEEE arithmetic"
#endif

namespace zenith::duel
{
static_assert(sizeof(double) == 8 && std::numeric_limits<double>::is_iec559);
constexpr double dt = 1.0 / 60.0;
constexpr int maxHp = 10000;
constexpr int maxLoss = maxHp * 35 / 100;
constexpr unsigned maxRewind = 9;
constexpr int comboLifetime = 45;
constexpr unsigned window = 32;
constexpr unsigned frameBytes = 304;
enum Counter
{
    Contacts, Friction, Casts, Scores, Evades, Stops, Escapes, Caps, Walls
};
enum Field
{
    Hp, Mp, Action, Dash, Guard, Armor, Stop, Cooldown, DashWait, Combo, Loss, Life,
    Gauge, BurstWait, Uses, Event, Lag, Word
};
enum EventMask
{
    Frozen = 1, Cast = 2, Evade = 4, Score = 8, Escape = 16, Capped = 32
};
enum Button
{
    Skill = 1, Dodge = 2, Parry = 4, Burst = 8
};
using Counts = std::array<int, Walls + 1>;

struct Actor
{
    std::uint64_t uid{};
    double x{}, z{}, y{};
    double vx{}, vz{}, vy{};
    std::array<int, Word + 1> state{maxHp, 100};

    bool held() const
    {
        return (state[Event] & Frozen) != 0;
    }

    bool protectedNow() const
    {
        return state[Dash] != 0 || state[Guard] != 0;
    }

    bool button(int mask) const
    {
        return ((state[Word] >> 4) & mask) != 0;
    }

    void receive(unsigned word, std::uint64_t tick)
    {
        state[Word] = static_cast<int>(word);
        state[Event] = 0;
        const unsigned rtt = (word >> 8) & 2047;
        const unsigned interpolation = word >> 19;
        const unsigned lag = ((rtt + 2 * interpolation) * 60) / 2000;
        state[Lag] = static_cast<int>(std::min<std::uint64_t>(tick, std::min(maxRewind, lag)));
    }
};

struct Frame
{
    std::uint64_t tick{};
    Counts counts{};
    Actor left{};
    Actor right{};

    void resume(const Frame &prior, unsigned first, unsigned second)
    {
        *this = prior;
        tick++;
        left.receive(first, tick);
        right.receive(second, tick);
    }
};

struct Snapshot
{
    std::uint8_t *dst;
    unsigned offset = 0;

    void put(std::uint64_t value, unsigned width)
    {
        for (unsigned i = 0; i < width; i++)
        {
            dst[offset++] = static_cast<std::uint8_t>(value >> (8 * i));
        }
    }

    void actor(const Actor &value)
    {
        put(value.uid, 8);
        for (double item : {value.x, value.z, value.y, value.vx, value.vz, value.vy})
        {
            put(zenith::bits::copy<std::uint64_t>(item), 8);
        }
        for (int item : value.state)
        {
            put(static_cast<unsigned>(item), 4);
        }
    }

    unsigned write(const Frame &frame)
    {
        put(0x314c5544, 4);
        put(frame.tick, 8);
        for (int item : frame.counts)
        {
            put(static_cast<unsigned>(item), 4);
        }
        actor(frame.left);
        actor(frame.right);
        return offset;
    }
};
static_assert(frameBytes == 12 + 4 * (Walls + 1) + 2 * (56 + 4 * (Word + 1)));
} // namespace zenith::duel
