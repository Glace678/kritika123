// 【模块职责】在明确满足指令集要求的主机上并行求八个独立粒子的旋度，保留同一单纯形角点和标量指数。
// 【上游入口与下游输出】zen_spark_flow 只把整组交给此处；零散尾部和不支持的设备继续使用标量。
// 【线程模型与不变量】无跨泳道归约，不能收缩乘加，不改时间、差分半径和三倍频噪声输入。
// 【安全修改指南（供人类与轻量 AI 阅读）】修改后核对 1 万种子、零值边界、每帧顶点与禁宽标量输出。
#pragma once
#include "spark_curl.hpp"
#if defined(__GNUC__) && !defined(__clang__) && defined(__x86_64__) && !defined(_WIN32) && !defined(ZSP_SCALAR)
#define ZSP_WIDE_AVAILABLE 1
#include <immintrin.h>
#pragma GCC push_options
#pragma GCC target("avx512f,avx512dq")
namespace zenith::sparks::wide
{
using Lane = __m512d;
using Bits = __m512i;
using Mask = __mmask8;

inline Lane fill(double x)
{
    return _mm512_set1_pd(x);
}

inline Bits words(Word x)
{
    return _mm512_set1_epi64(x);
}

inline Mask larger(Lane a, Lane b)
{
    return _mm512_cmp_pd_mask(a, b, _CMP_GT_OQ);
}

inline Lane pick(Mask mask, Lane yes, Lane no)
{
    return _mm512_mask_blend_pd(mask, no, yes);
}

inline Bits lower(Bits values)
{
    return values & words(0xffffffffU);
}

inline Bits product(Bits a, Word b)
{
    return _mm512_maskz_mul_epu32(255, a, words(b));
}

inline Bits fold(Bits bits)
{
    bits ^= _mm512_maskz_srli_epi64(255, bits, 16);
    bits = lower(product(bits, 0x7feb352dU));
    bits ^= _mm512_maskz_srli_epi64(255, bits, 15);
    bits = lower(product(bits, 0x846ca68bU));
    return bits ^ _mm512_maskz_srli_epi64(255, bits, 16);
}

struct Triple
{
    Lane x;
    Lane y;
    Lane z;

    Triple operator+(Triple r) const
    {
        return {x + r.x, y + r.y, z + r.z};
    }
    Triple operator-(Triple r) const
    {
        return {x - r.x, y - r.y, z - r.z};
    }
    Triple operator*(Lane s) const
    {
        return {x * s, y * s, z * s};
    }
    Lane square() const
    {
        return x * x + y * y + z * z;
    }
};

struct Corner
{
    Mask x;
    Mask y;
    Mask z;
};

struct Cell
{
    Bits x;
    Bits y;
    Bits z;

    Bits key(Word seed, Corner shift) const
    {
        const Bits a = product(_mm512_mask_add_epi64(x, shift.x, x, words(1)), 0x8da6b343U);
        const Bits b = product(_mm512_mask_add_epi64(y, shift.y, y, words(1)), 0xd8163841U);
        const Bits c = product(_mm512_mask_add_epi64(z, shift.z, z, words(1)), 0xcb1ab31fU);
        return fold(lower(a ^ b ^ c ^ words(seed)));
    }
};

// 对 n=bits>>2≤2³⁰−1，令 n=3q+r，则 n·0xAAAAAAAB mod 2³²=q+r·0xAAAAAAAB mod 2³²。
// q≤(2³⁰−1)/3，r=0,1,2 分别有高两位 00、10、01；这些恰好选择 XY、XZ、YZ 三组梯度。
inline Lane gradient(Triple point, Bits bits)
{
    const Bits group = product(_mm512_maskz_srli_epi64(255, bits, 2), 0xaaaaaaabU);
    const Mask yz = _mm512_test_epi64_mask(group, words(1U << 30));
    const Mask withZ = _mm512_test_epi64_mask(group, words(3U << 30));
    const Mask negativeA = _mm512_test_epi64_mask(bits, words(2));
    const Mask negativeB = _mm512_test_epi64_mask(bits, words(1));
    const Lane first = pick(yz, point.y, point.x);
    const Lane second = pick(withZ, point.z, point.y);
    return pick(negativeA, -first, first) + pick(negativeB, -second, second);
}

inline Triple corner(Word seed, const Cell &cell, Corner shift, Triple location, double unskew)
{
    const Lane one = fill(1.);
    const Triple vertex{
        pick(shift.x, one, Lane{}) - unskew, pick(shift.y, one, Lane{}) - unskew,
        pick(shift.z, one, Lane{}) - unskew,
    };
    const Triple r = location - vertex;
    const Lane weight = .5 - r.square();
    const Mask inside = larger(weight, Lane{});
    if (!inside)
    {
        return Triple{Lane{}, Lane{}, Lane{}};
    }
    const Bits key = cell.key(seed, shift);
    const Lane a = gradient(r, key);
    const Lane b = gradient(r, _mm512_maskz_srli_epi64(255, key, 10));
    const Lane c = gradient(r, _mm512_maskz_srli_epi64(255, key, 20));
    const Lane square = weight * weight;
    const Lane factor = square * square;
    return {
        _mm512_maskz_mul_pd(inside, a, factor),
        _mm512_maskz_mul_pd(inside, b, factor),
        _mm512_maskz_mul_pd(inside, c, factor),
    };
}

inline Lane floorLane(Lane value)
{
    return _mm512_maskz_roundscale_pd(255, value, _MM_FROUND_TO_NEG_INF) + Lane{};
}

inline Triple simplex(Triple at, Word seed)
{
    const Lane skew = (at.x + at.y + at.z) / 3.;
    const Triple whole{floorLane(at.x + skew), floorLane(at.y + skew), floorLane(at.z + skew)};
    const Cell cell{
        _mm512_maskz_cvttpd_epi64(255, whole.x), _mm512_maskz_cvttpd_epi64(255, whole.y),
        _mm512_maskz_cvttpd_epi64(255, whole.z),
    };
    const Lane undo = (whole.x + whole.y + whole.z) / 6.;
    const Triple r = at - (whole - Triple{undo, undo, undo});
    const Mask yx = larger(r.y, r.x);
    const Mask zx = larger(r.z, r.x);
    const Mask zy = larger(r.z, r.y);
    const Corner first{Mask(~yx & ~zx), Mask(yx & ~zy), Mask(zx & zy)};
    const Corner second{Mask(~yx | ~zx), Mask(yx | ~zy), Mask(zx | zy)};
    return corner(seed, cell, {}, r, 0.) + corner(seed, cell, first, r, 1. / 6.)
        + corner(seed, cell, second, r, 1. / 3.) + corner(seed, cell, {255, 255, 255}, r, .5);
}

inline Lane exponential(Lane z)
{
    alignas(64) double buffer[8];
    _mm512_store_pd(buffer, z);
    for (double &item : buffer)
    {
        item = std::exp(item);
    }
    return _mm512_load_pd(buffer);
}

inline Triple potential(Triple at, const Turbulence &flow)
{
    constexpr Vector axis{.36, -.48, .8};
    constexpr Vector drift{.13, -.19, .21};
    Triple value{Lane{}, Lane{}, Lane{}};
    double frequency = 1.2;
    double strength = 4.;
    for (Word octave = 0; octave < 3; ++octave)
    {
        const auto travel = drift * (flow.seconds * (octave + 1));
        const Triple move{fill(travel.x), fill(travel.y), fill(travel.z)};
        const Triple q = at * fill(frequency) + move;
        value = value + simplex(q, flow.seed + 0x9e3779b9U * octave) * fill(strength);
        strength *= .25;
        frequency *= 2.;
    }
    for (int i = 0; i < 4; ++i)
    {
        const Lane x = at.x - 3. * i;
        const Triple around{
            axis.y * at.z - axis.z * at.y, axis.z * x - axis.x * at.z, axis.x * at.y - axis.y * x,
        };
        const Lane r = around.square() - .48;
        const Lane z = axis.x * x + axis.y * at.y + axis.z * at.z;
        value = value + around * (.12 * exponential(-3. * r * r - 4. * z * z));
    }
    return value;
}

inline Triple velocity(Triple at, const Turbulence &flow)
{
    const Triple x{fill(pitch), Lane{}, Lane{}};
    const Triple y{Lane{}, fill(pitch), Lane{}};
    const Triple z{Lane{}, Lane{}, fill(pitch)};
    const Triple dx = potential(at + x, flow) - potential(at - x, flow);
    const Triple dy = potential(at + y, flow) - potential(at - y, flow);
    const Triple dz = potential(at + z, flow) - potential(at - z, flow);
    return Triple{dy.z - dz.y, dz.x - dx.z, dx.y - dy.x} * fill(.5 / pitch);
}

inline void batch(const double *start, double *out, Word count, const Turbulence &flow)
{
    const auto indices = _mm512_set_epi64(21, 18, 15, 12, 9, 6, 3, 0);
    for (Word i = 0; i < 3 * count; i += 24)
    {
        const Triple points{
            _mm512_mask_i64gather_pd(Lane{}, 255, indices, start + i, 8),
            _mm512_mask_i64gather_pd(Lane{}, 255, indices, start + i + 1, 8),
            _mm512_mask_i64gather_pd(Lane{}, 255, indices, start + i + 2, 8),
        };
        const auto speed = velocity(points, flow);
        _mm512_i64scatter_pd(out + i, indices, speed.x, 8);
        _mm512_i64scatter_pd(out + i + 1, indices, speed.y, 8);
        _mm512_i64scatter_pd(out + i + 2, indices, speed.z, 8);
    }
}
} // namespace zenith::sparks::wide
#pragma GCC pop_options
#endif

namespace zenith::sparks
{
constexpr unsigned admitted(bool avx, bool avx2, bool foundation, bool doubleQuad)
{
    return avx && avx2 && foundation && doubleQuad ? 8 : 1;
}

inline unsigned flowWidth()
{
#ifdef ZSP_WIDE_AVAILABLE
    return admitted(__builtin_cpu_supports("avx"), __builtin_cpu_supports("avx2"),
                    __builtin_cpu_supports("avx512f"), __builtin_cpu_supports("avx512dq"));
#else
    return 1;
#endif
}
} // namespace zenith::sparks
