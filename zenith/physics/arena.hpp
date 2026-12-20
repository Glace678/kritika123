// 【模块职责】60 Hz 双人练习房间的共享顿帧、优先闪避、有限几何回溯和确定性重算。
// 【上游入口与下游输出】kpu_duel_* 桥接收已核定的双人本地动作，生成逐帧快照，不处理游戏网络。
// 【线程模型与不变量】每个 Arena 单写，32 帧环覆盖修正与重算所需的两重 9 帧回溯。
// 【安全修改指南（供人类与轻量 AI 阅读）】与服务端 DuelTimeline 同步测试，拒绝把本地规则当作正式职业参数。
#pragma once
#include "arena_motion.hpp"

namespace zenith::duel
{
inline bool requested(const Actor &actor)
{
    const auto &s = actor.state;
    const bool ready = s[Gauge] >= 28 && s[Uses] < 2 && s[BurstWait] == 0;
    return actor.button(Burst) && ready && (s[Loss] > maxHp * 28 / 100 || s[Combo] > 10);
}

inline void resetDistance(Actor &actor, bool used, double x, Counts &counts)
{
    auto &s = actor.state;
    actor.x = x;
    actor.y = 0;
    actor.z = 0;
    actor.vx = 0;
    actor.vy = 0;
    actor.vz = 0;
    for (auto key : {Stop, Combo, Life, Loss, Dash, Guard, Armor})
    {
        s[key] = 0;
    }
    if (used)
    {
        s[Gauge] = 0;
        s[Uses]++;
        s[BurstWait] = 45 * 60;
        s[Event] = Escape;
        counts[Escapes]++;
    }
}

inline bool escape(Frame &frame)
{
    const bool left = requested(frame.left);
    const bool right = requested(frame.right);
    if (!left && !right)
    {
        return false;
    }
    resetDistance(frame.left, left, -2.0, frame.counts);
    resetDistance(frame.right, right, 2.0, frame.counts);
    return true;
}

inline void prepare(Actor &actor, Counts &counts)
{
    auto &s = actor.state;
    if (s[Stop] > 0)
    {
        s[Event] |= Frozen;
        s[Stop]--;
        counts[Stops]++;
        return;
    }
    s[Action]++;
    s[Armor] = 0;
    s[Mp] = std::min(100, s[Mp] + 1);
    for (auto key : {Dash, Guard, Cooldown, DashWait, BurstWait})
    {
        s[key] = std::max(0, s[key] - 1);
    }
    if (s[Life] > 0 && --s[Life] == 0)
    {
        s[Combo] = 0;
        s[Loss] = 0;
    }
    if (s[DashWait] == 0 && actor.button(Dodge | Parry))
    {
        if (actor.button(Dodge))
        {
            s[Dash] = 5;
        }
        else
        {
            s[Guard] = 3;
        }
        s[DashWait] = 24;
    }
    if (!actor.protectedNow() && actor.button(Skill) && s[Cooldown] == 0 && s[Mp] >= 10)
    {
        s[Event] |= Cast;
        s[Cooldown] = 8;
        s[Armor] = 1;
        s[Mp] -= 10;
        counts[Casts]++;
    }
}

inline void score(Actor &source, Actor &target, Counts &counts)
{
    auto &defender = target.state;
    const int lost = std::min(defender[Hp], std::min(600, maxLoss - defender[Loss]));
    if (lost < 600 && defender[Hp] >= 600)
    {
        defender[Event] |= Capped;
        counts[Caps]++;
    }
    if (lost <= 0)
    {
        return;
    }
    source.state[Event] |= Score;
    source.state[Stop] = std::max(3, source.state[Stop]);
    defender[Stop] = std::max(5, defender[Stop]);
    defender[Hp] -= lost;
    defender[Loss] += lost;
    defender[Combo]++;
    defender[Life] = comboLifetime;
    const int credit = (lost * 100) / maxHp + (target.y > 0 ? 1 : 0);
    defender[Gauge] = std::min(28, defender[Gauge] + credit);
    if (defender[Armor] == 0 && !target.held())
    {
        target.vy = 2.4;
    }
    counts[Scores]++;
}

inline bool valid(unsigned word)
{
    return (word & 3) != 3 && (word & 12) != 12 && ((word >> 8) & 2047) <= 2000 && (word >> 19) <= 100;
}

class Arena
{
    friend class FlightRecorder;
    friend class ReplayReader;
    std::array<Frame, window> ring{};
    std::uint64_t current = 0;
    const unsigned mode;

    Frame &slot(std::uint64_t tick)
    {
        return ring[tick & (window - 1)];
    }

    bool eligible(Frame &next, bool left)
    {
        const auto &source = left ? next.left : next.right;
        auto &target = left ? next.right : next.left;
        if ((source.state[Event] & Cast) == 0)
        {
            return false;
        }
        const auto start = current - source.state[Lag];
        bool matched = false;
        bool protectedSeat = false;
        for (auto at = current; ; --at)
        {
            const auto &now = slot(at);
            if ((now.left.state[Event] | now.right.state[Event]) & Escape)
            {
                break;
            }
            const auto &opponent = left ? now.right : now.left;
            protectedSeat |= opponent.protectedNow();
            const auto &prior = at > start ? slot(at - 1) : now;
            matched |= overlap(prior, now);
            if (at == start)
            {
                break;
            }
        }
        if (matched && protectedSeat)
        {
            target.state[Event] |= Evade;
            next.counts[Evades]++;
        }
        return matched && !protectedSeat;
    }

    void step(unsigned a, unsigned b)
    {
        auto &next = slot(current + 1);
        next.resume(slot(current), a, b);
        current++;
        if (next.left.state[Hp] == 0 || next.right.state[Hp] == 0 || escape(next))
        {
            return;
        }
        prepare(next.left, next.counts);
        prepare(next.right, next.counts);
        move(next, mode);
        const bool first = eligible(next, true);
        const bool second = eligible(next, false);
        if (first)
        {
            score(next.left, next.right, next.counts);
        }
        if (second)
        {
            score(next.right, next.left, next.counts);
        }
    }

public:
    Arena(std::uint64_t first, std::uint64_t second, unsigned backend) : mode(backend)
    {
        ring[0].left.uid = first;
        ring[0].right.uid = second;
        ring[0].left.x = -.65;
        ring[0].right.x = .65;
    }

    bool advance(unsigned first, unsigned second)
    {
        if (!valid(first) || !valid(second) || current >= 24 * 3600 * 60)
        {
            return false;
        }
        step(first, second);
        return true;
    }

    bool correct(std::uint64_t tick, std::uint64_t uid, unsigned input)
    {
        if (tick < 1 || tick > current || current - tick > maxRewind || !valid(input))
        {
            return false;
        }
        const auto &first = slot(tick);
        if (uid != first.left.uid && uid != first.right.uid)
        {
            return false;
        }
        const auto last = current;
        current = tick - 1;
        for (auto at = tick; at <= last; ++at)
        {
            const auto &old = slot(at);
            const unsigned left = at == tick && uid == old.left.uid ? input : old.left.state[Word];
            const unsigned right = at == tick && uid == old.right.uid ? input : old.right.state[Word];
            step(left, right);
        }
        return true;
    }

    // Read the exact segment visited by eligible(); scoring does not change position, Guard or Escape.
    bool castSegment(unsigned seat, unsigned age, Frame *pair) const
    {
        const auto &cast = ring[current & (window - 1)];
        const auto &source = seat == 0 ? cast.left : cast.right;
        const unsigned lag = source.state[Lag];
        if (seat > 1 || age > lag || (source.state[Event] & Cast) == 0)
        {
            return false;
        }
        for (unsigned offset = 0; offset <= age; offset++)
        {
            const auto &candidate = ring[(current - offset) & (window - 1)];
            if ((candidate.left.state[Event] | candidate.right.state[Event]) & Escape)
            {
                return false;
            }
        }
        const auto at = current - age;
        pair[0] = ring[(at - (age < lag ? 1 : 0)) & (window - 1)];
        pair[1] = ring[at & (window - 1)];
        return true;
    }

    unsigned history(std::uint64_t tick, std::uint8_t *dst, unsigned bytes)
    {
        if (tick > current || current - tick >= window || !dst || bytes < frameBytes)
        {
            return 0;
        }
        return Snapshot{dst}.write(slot(tick));
    }
};
} // namespace zenith::duel
