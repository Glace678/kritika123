// 【模块职责】定义自有双人练习的 DLR1 回放片段，检查结构、校验和、状态字段与前置历史。
// 【上游入口与下游输出】记录器写入原生快照和定长输入；离线读取器复算后才交付整帧 DUL1。
// 【线程模型与不变量】记录格式逐字段小端，不依赖结构体填充。CRC 仅发现损坏，不验证身份或来源。
// 【安全修改指南（供人类与轻量 AI 阅读）】仅用于自己的离线练习。不得由回放恢复线上会话、奖励、权限或存档。
#pragma once
#include "portable_bits.hpp"
#include "arena.hpp"
#include <cstring>
#include <memory>

namespace zenith::duel::clip
{
using Byte = std::uint8_t;
using Word32 = std::uint32_t;
using State = std::array<Byte, frameBytes>;
constexpr unsigned maximum = 600;
constexpr unsigned finish = 300;
constexpr unsigned stride = 30;
constexpr unsigned prefix = maxRewind + 1;
constexpr unsigned header = 32;
constexpr unsigned record = 20;
constexpr unsigned marker = 0x31524c44;
constexpr unsigned day = 24 * 3600 * 60;

constexpr unsigned capacity(unsigned ticks)
{
    return header + frameBytes * prefix + (ticks + stride - 1) * record;
}

inline Word32 load(const Byte *source)
{
    return Word32(source[0]) | (Word32(source[1]) << 8) | (Word32(source[2]) << 16) | (Word32(source[3]) << 24);
}

inline std::uint64_t wide(const Byte *source)
{
    return load(source) | (std::uint64_t(load(source + 4)) << 32);
}

inline void store(Byte *target, Word32 value)
{
    for (unsigned i = 0; i < 4; ++i)
    {
        target[i] = Byte(value >> (i * 8));
    }
}

inline constexpr auto codes = [] {
    std::array<Word32, 256> table{};
    for (unsigned byte = 0; byte < 256; ++byte)
    {
        Word32 poly = byte;
        for (int step = 0; step < 8; ++step)
        {
            poly = (poly >> 1) ^ ((poly & 1) ? 0xedb88320U : 0U);
        }
        table[byte] = poly;
    }
    return table;
}();

inline Word32 crc(const Byte *source, unsigned bytes, Word32 start = 0)
{
    Word32 value = ~start;
    for (unsigned i = 0; i < bytes; ++i)
    {
        value = (value >> 8) ^ codes[Byte(value ^ source[i])];
    }
    return ~value;
}

struct Layout
{
    unsigned last{};
    unsigned count{};
    unsigned base{};
    unsigned history{};
    unsigned warm{};
    unsigned bytes{};

    bool set(unsigned end, unsigned ticks)
    {
        if (end > day || !ticks || ticks > maximum || ticks > end)
        {
            return false;
        }
        last = end;
        count = ticks;
        const unsigned anchor = end - ticks;
        // 每 30 帧留前十个状态，恢复到目标起点之前至多额外重演 29 个输入。
        history = std::min(prefix, anchor + 1);
        base = (anchor + 1 - history) / stride * stride;
        warm = anchor + 1 - history - base;
        bytes = header + history * frameBytes + (count + warm) * record;
        return true;
    }

    Word32 checksum(const Byte *src) const
    {
        return crc(src + header, bytes - header, crc(src, header - 4));
    }

    void seal(Byte *dst) const
    {
        store(dst, marker);
        store(dst + 4, bytes);
        store(dst + 8, last);
        store(dst + 12, count);
        store(dst + 16, base);
        store(dst + 20, history);
        store(dst + 24, warm);
        store(dst + 28, checksum(dst));
    }

    bool open(const Byte *src, unsigned size)
    {
        if (!src || size < header || size > capacity(maximum) || load(src) != marker)
        {
            return false;
        }
        return set(load(src + 8), load(src + 12)) && bytes == size && load(src + 4) == bytes
            && load(src + 16) == base && load(src + 20) == history && load(src + 24) == warm
            && load(src + 28) == checksum(src);
    }
};

struct Decoder
{
    const Byte *data;

    bool actor(const Byte *src, Actor &actor) const
    {
        actor.uid = wide(src);
        if (!actor.uid || actor.uid > INT64_MAX)
        {
            return false;
        }
        src += 8;
        for (double *field : {&actor.x, &actor.z, &actor.y, &actor.vx, &actor.vz, &actor.vy})
        {
            *field = zenith::bits::copy<double>(wide(src));
            if (!(std::abs(*field) <= 1000.))
            {
                return false;
            }
            src += 8;
        }
        constexpr Word32 limits[]{
            maxHp, 100, day, 5, 3, 1, 5, 8, 24, day, maxLoss, comboLifetime,
            28, 2700, 2, 63, maxRewind, 0x03ffffff,
        };
        static_assert(std::size(limits) == Word + 1);
        for (unsigned i = 0; i <= Word; ++i)
        {
            const auto value = load(src + 4 * i);
            if (value > limits[i])
            {
                return false;
            }
            actor.state[i] = int(value);
        }
        return valid(actor.state[Word]);
    }

    bool decode(Frame &out, unsigned tick) const
    {
        if (load(data) != 0x314c5544 || wide(data + 4) != tick)
        {
            return false;
        }
        out.tick = tick;
        for (unsigned i = 0; i < out.counts.size(); ++i)
        {
            const auto value = load(data + 12 + i * 4);
            if (value > day * 16)
            {
                return false;
            }
            out.counts[i] = int(value);
        }
        if (!actor(data + 48, out.left) || !actor(data + 176, out.right) || out.left.uid == out.right.uid)
        {
            return false;
        }
        return out.left.state[Lag] <= int(tick) && out.right.state[Lag] <= int(tick);
    }
};
} // namespace zenith::duel::clip
