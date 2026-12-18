// 【模块职责】为镜头角加加速度上界寻找最短的可表示时长，在临界处始终向安全侧舍入。
// 【上游入口与下游输出】SQUAD 给出归一化上界及请求时长，返回满足 1799·秒³ ≥ 10·上界的时长或负值。
// 【线程模型与不变量】只用局部整数；非负 binary64 的位模式按数值递增，尾数乘积可精确容纳在 192 位内。
// 【安全修改指南（供人类与轻量 AI 阅读）】更改最短或最长片长时须重验移位范围、精确等号与相邻浮点数。
#pragma once
#include "../../zenith/physics/portable_bits.hpp"
#include <array>
#include <cmath>
#include <cstdint>
#include <limits>

namespace zenith::cinema::duration
{
static_assert(sizeof(double) == 8 && std::numeric_limits<double>::is_iec559);
static_assert(std::numeric_limits<double>::digits == 53);
using Word = std::uint64_t;
using Limb = std::uint32_t;
using Wide = std::array<Limb, 6>;
constexpr Word hidden = Word{1} << 52;

inline Wide multiply(const Wide &value, Word factor)
{
    // 先乘低 32 位再累加高 21 位。单次乘积、进位和已有低位相加至多为 2⁶⁴−1。
    Wide product{};
    for (int part = 0; part < 2; ++part)
    {
        const Word chunk = Limb(factor >> (32 * part));
        Word carry = 0;
        for (int i = part; i < 6; ++i)
        {
            const Word sum = chunk * value[i - part] + carry + product[i];
            product[i] = Limb(sum);
            carry = sum >> 32;
        }
    }
    return product;
}

inline bool covers(Word seconds, Word jerk)
{
    // 被比较的两个数都是正规正数。若 s=M·2^e，J=N·2^f，则只需比较 1799 M³ 与 10 N·2^(f−3e)。
    const int shift = int(jerk >> 52) - 3 * int(seconds >> 52) + 2150;
    const Word m = hidden | (seconds & (hidden - 1));
    const Word n = 10 * (hidden | (jerk & (hidden - 1)));
    // 右端最多 57 位。超出左端 170 位时直接拒绝；移位绝不可按机器字长取模。
    if (shift + int(std::bit_width(n)) > 170)
    {
        return false;
    }
    Wide cube{1799};
    for (int k = 0; k < 3; ++k)
    {
        cube = multiply(cube, m);
    }
    for (int i = 5; i >= 0; --i)
    {
        const int right = i * 32 - shift;
        Limb target = 0;
        if (right >= 0 && right < 64)
        {
            target = Limb(n >> right);
        }
        else if (-32 < right && right < 0)
        {
            target = Limb(n << -right);
        }
        if (cube[i] != target)
        {
            return cube[i] > target;
        }
    }
    return true;
}

inline double minimum(double requested, double jerk)
{
    constexpr double ceiling = 120.;
    constexpr double limit = 1799. * ceiling * ceiling * ceiling / 10.;
    if (!(requested >= .001 && requested <= ceiling && jerk >= 0. && jerk <= limit))
    {
        return -1.;
    }
    // 最短 1 毫秒的容量为 1.799×10⁻⁷；该捷径同时覆盖零和全部次正规上界。
    if (jerk <= 1.e-7)
    {
        return requested;
    }
    const Word j = zenith::bits::copy<Word>(jerk);
    Word left = zenith::bits::copy<Word>(requested);
    Word right = zenith::bits::copy<Word>(ceiling);
    if (covers(left, j))
    {
        return requested;
    }
    // 左端已知不合格，右端由 limit 的精确整数等式保证合格。相邻时右端即所需上取值。
    while (right - left > 1)
    {
        const Word middle = left + (right - left) / 2;
        if (covers(middle, j))
        {
            right = middle;
        }
        else
        {
            left = middle;
        }
    }
    return zenith::bits::copy<double>(right);
}
} // namespace zenith::cinema::duration
