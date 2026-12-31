// 【模块职责】将八条互不依赖的浅水行或列并行推进；与标量版复用相同的压力、限流和岸线公式。
// 【上游入口与下游输出】仅在处理器支持时由浅水步进器调度完整八路或八个等长区段，其余走标量。
// 【线程模型与不变量】原地单线程，先读取前后邻点，再提交已离开重构窗口的旧单元；禁止收缩乘加。
// 【安全修改指南（供人类与轻量 AI 阅读）】改计算次序后运行 water_check 的全湿、半干随机逐位对账。
#pragma once
#include "water_flux.hpp"
#if defined(__GNUC__) && !defined(__clang__) && defined(__x86_64__) && !defined(_WIN32) && !defined(ZENITH_FORCE_SCALAR)
#include <immintrin.h>
#include <limits>
#define ZENITH_WATER_X86 1
#pragma GCC push_options
#pragma GCC target("avx512f,avx512dq")
namespace zenith::water::wide
{
using Lane = __m512d;
using Mask = __mmask8;

inline Lane fill(double value)
{
    return _mm512_set1_pd(value);
}
inline Lane select(Mask mask, Lane yes, Lane no)
{
    return _mm512_mask_blend_pd(mask, no, yes);
}
inline Lane masked(Mask mask, Lane input)
{
    return _mm512_maskz_mov_pd(mask, input);
}
inline Lane minimum(Lane left, Lane right)
{
    return _mm512_maskz_min_pd(255, left, right);
}
inline Lane maximum(Lane left, Lane right)
{
    return _mm512_maskz_max_pd(255, left, right);
}
inline Mask less(Lane left, Lane right)
{
    return _mm512_cmp_pd_mask(left, right, _CMP_LT_OQ);
}
inline Mask equal(Lane left, Lane right)
{
    return _mm512_cmp_pd_mask(left, right, _CMP_EQ_OQ);
}
inline Lane absValue(Lane value)
{
    return _mm512_abs_pd(value);
}
inline Lane limited(Lane previous, Lane center, Lane next)
{
    const Lane left = center - previous;
    const Lane right = next - center;
    const Lane cap = 2. * minimum(absValue(left), absValue(right));
    const Lane delta = minimum(cap, .5 * absValue(next - previous));
    const Lane signedDelta = select(less(left, Lane{}), -delta, delta);
    return masked(less(Lane{}, left * right), signedDelta * .5);
}

struct Pack
{
    Lane height;
    Lane normal;
    Lane lateral;
    Lane bed;
};
struct Edge
{
    Lane surface;
    Lane bottom;
    Lane normal;
    Lane lateral;
};
struct Pair
{
    Edge low;
    Edge high;
    Lane pressure;
};
struct Flow
{
    Lane mass;
    Lane normal;
    Lane lateral;
    Lane leftPressure;
    Lane rightPressure;
};

// 重构时同时计算深度保正掩码，使退化到单元常值的每一条泳道与标量分支完全相同。
inline Pair predictor(Pack prev, Pack cell, Pack next, double lambda)
{
    const Lane shallow = minimum(minimum(prev.height, cell.height), next.height);
    const Lane deep = maximum(maximum(prev.height, cell.height), next.height);
    Mask regular = less(fill(dryDepth), shallow) & ~less(shallow, .25 * deep);
    const Lane eta = cell.height + cell.bed;
    Lane surface = limited(prev.height + prev.bed, eta, next.height + next.bed);
    Lane bottom = limited(prev.bed, cell.bed, next.bed);
    Lane normal = limited(prev.normal, cell.normal, next.normal);
    Lane lateral = limited(prev.lateral, cell.lateral, next.lateral);
    const Lane difference = surface - bottom;
    regular &= less(.25 * cell.height, minimum(cell.height - difference, cell.height + difference));
    regular &= less(absValue(difference) + .25 * cell.height, cell.height - lambda * normal);
    surface = masked(regular, surface);
    bottom = masked(regular, bottom);
    normal = masked(regular, normal);
    lateral = masked(regular, lateral);
    const Lane delta = surface - bottom;
    const Mask wet = less(fill(dryDepth), cell.height);
    const Lane low = _mm512_maskz_div_pd(wet, cell.normal - normal, cell.height - delta);
    const Lane high = _mm512_maskz_div_pd(wet, cell.normal + normal, cell.height + delta);
    const Lane changed = low * (cell.normal - normal) - high * (cell.normal + normal);
    const Lane along = low * (cell.lateral - lateral) - high * (cell.lateral + lateral);
    const Lane depth = cell.height - lambda * normal;
    const Lane pressure = gravity * (2. * surface);
    const Lane hu = cell.normal + (.5 * lambda) * (changed - cell.height * pressure);
    const Lane hv = cell.lateral + (.5 * lambda) * along;
    const Lane inverseLow = _mm512_maskz_div_pd(wet, fill(1), depth - delta);
    const Lane inverseHigh = _mm512_maskz_div_pd(wet, fill(1), depth + delta);
    const Lane center = eta - lambda * normal;
    return {
        {center - surface, cell.bed - bottom, (hu - normal) * inverseLow, (hv - lateral) * inverseLow},
        {center + surface, cell.bed + bottom, (hu + normal) * inverseHigh, (hv + lateral) * inverseHigh},
        depth * pressure,
    };
}

// 正负流向按泳道选择。干床和同值态使用一致物理通量，拒绝零波速差除法。
inline Flow interfaceFlux(Edge left, Edge right)
{
    const Lane crest = maximum(left.bottom, right.bottom);
    const Lane low = maximum(Lane{}, left.surface - crest);
    const Lane high = maximum(Lane{}, right.surface - crest);
    const Lane leftPressure = .5 * gravity * low * low;
    const Lane rightPressure = .5 * gravity * high * high;
    const Lane leftSpeed = masked(less(fill(dryDepth), low), left.normal);
    const Lane rightSpeed = masked(less(fill(dryDepth), high), right.normal);
    const Lane leftMass = low * leftSpeed;
    const Lane rightMass = high * rightSpeed;
    const Lane normalLeft = leftMass * leftSpeed + leftPressure;
    const Lane normalRight = rightMass * rightSpeed + rightPressure;
    const Lane waveLeft = _mm512_maskz_sqrt_pd(255, gravity * low);
    const Lane waveRight = _mm512_maskz_sqrt_pd(255, gravity * high);
    const Lane lower = minimum(leftSpeed - waveLeft, rightSpeed - waveRight);
    const Lane upper = maximum(leftSpeed + waveLeft, rightSpeed + waveRight);
    const Mask same = equal(low, high) & equal(leftSpeed, rightSpeed) & equal(left.lateral, right.lateral);
    const Mask takeLeft = same | ~less(lower, Lane{});
    const Mask takeRight = ~less(Lane{}, upper);
    const Lane transport = lower * upper;
    const Lane mass = upper * leftMass - lower * rightMass + transport * (high - low);
    const Lane momentum = upper * normalLeft - lower * normalRight + transport * (rightMass - leftMass);
    const Lane advection = upper * leftMass * left.lateral - lower * rightMass * right.lateral;
    const Lane jump = transport * (high * right.lateral - low * left.lateral);
    const Lane scale = _mm512_maskz_div_pd(~(takeLeft | takeRight), fill(1), upper - lower);
    const Lane lateral = select(takeRight, rightMass * right.lateral, (advection + jump) * scale);
    return {
        select(takeLeft, leftMass, select(takeRight, rightMass, mass * scale)),
        select(takeLeft, normalLeft, select(takeRight, normalRight, momentum * scale)),
        select(takeLeft, leftMass * left.lateral, lateral),
        leftPressure,
        rightPressure,
    };
}

inline Edge mirror(Edge side)
{
    side.normal = -side.normal;
    return side;
}

// 每个单元连续存四个 double；先成对读取八格，再用寄存器转置避免离散 gather 与 scatter。
inline Pack transpose(Pack input)
{
    const Lane low01 = _mm512_maskz_unpacklo_pd(255, input.height, input.normal);
    const Lane high01 = _mm512_maskz_unpackhi_pd(255, input.height, input.normal);
    const Lane low23 = _mm512_maskz_unpacklo_pd(255, input.lateral, input.bed);
    const Lane high23 = _mm512_maskz_unpackhi_pd(255, input.lateral, input.bed);
    const auto first = _mm512_setr_epi64(0, 1, 8, 9, 4, 5, 12, 13);
    const auto second = _mm512_setr_epi64(2, 3, 10, 11, 6, 7, 14, 15);
    return {
        _mm512_permutex2var_pd(low01, first, low23),
        _mm512_permutex2var_pd(high01, first, high23),
        _mm512_permutex2var_pd(low01, second, low23),
        _mm512_permutex2var_pd(high01, second, high23),
    };
}

struct Strip
{
    KpuWaterCell *data;
    int stride;
    int step;

    Lane loadPair(const KpuWaterCell *start) const
    {
        const __m256d low = _mm256_loadu_pd(&start->h);
        const __m256d high = _mm256_loadu_pd(&start[4 * step].h);
        return _mm512_maskz_insertf64x4(255, _mm512_castpd256_pd512(low), high, 1);
    }
    Pack load(int index) const
    {
        const auto start = data + index * stride;
        Pack result = transpose({loadPair(start), loadPair(start + step),
                                 loadPair(start + 2 * step), loadPair(start + 3 * step)});
        if (stride != 1)
        {
            std::swap(result.normal, result.lateral);
        }
        return result;
    }
    void storePair(KpuWaterCell *start, Lane value) const
    {
        _mm256_storeu_pd(&start->h, _mm512_maskz_extractf64x4_pd(15, value, 0));
        _mm256_storeu_pd(&start[4 * step].h, _mm512_maskz_extractf64x4_pd(15, value, 1));
    }
    void store(int index, Pack updated) const
    {
        auto start = data + index * stride;
        if (stride != 1)
        {
            std::swap(updated.normal, updated.lateral);
        }
        const Pack result = transpose(updated);
        storePair(start, result.height);
        storePair(start + step, result.normal);
        storePair(start + 2 * step, result.lateral);
        storePair(start + 3 * step, result.bed);
    }
};

// 只接收八条等长、无交错的有效区段。每条各自镜像两端，不把同一掩码行的空洞连起来。
struct Segments
{
    KpuWaterCell *const *starts;
    int stride;

    Lane pair(int k, int offset) const
    {
        const __m256d low = _mm256_loadu_pd(&starts[k][offset].h);
        const __m256d high = _mm256_loadu_pd(&starts[k + 4][offset].h);
        return _mm512_maskz_insertf64x4(255, _mm512_castpd256_pd512(low), high, 1);
    }

    Pack load(int index) const
    {
        const int off = stride * index;
        Pack result = transpose({pair(0, off), pair(1, off), pair(2, off), pair(3, off)});
        if (stride != 1)
        {
            std::swap(result.normal, result.lateral);
        }
        return result;
    }

    void scatter(int k, int offset, Lane value) const
    {
        _mm256_storeu_pd(&starts[k][offset].h, _mm512_maskz_extractf64x4_pd(15, value, 0));
        _mm256_storeu_pd(&starts[k + 4][offset].h, _mm512_maskz_extractf64x4_pd(15, value, 1));
    }

    void store(int index, Pack updated) const
    {
        const int off = index * stride;
        if (stride != 1)
        {
            std::swap(updated.normal, updated.lateral);
        }
        const Pack result = transpose(updated);
        scatter(0, off, result.height);
        scatter(1, off, result.normal);
        scatter(2, off, result.lateral);
        scatter(3, off, result.bed);
    }
};

inline Lane loadPair(const KpuWaterCell *source)
{
    const auto first = _mm256_loadu_pd(&source->h);
    const auto next = _mm256_loadu_pd(&source[4].h);
    return _mm512_maskz_insertf64x4(255, _mm512_castpd256_pd512(first), next, 1);
}

inline Mask activeMask(const uint8_t *mask, int index)
{
    if (!mask)
    {
        return 255;
    }
    unsigned bits = 0;
    for (int k = 0; k < 8; ++k)
    {
        bits |= unsigned(mask[index + k] != 0) << k;
    }
    return static_cast<Mask>(bits);
}

// 对连续八格同时计算允许传播速度，非法深度、地形或干区动量直接拒绝整步；掩码为零的空洞跳过校验。
inline double maxWave(const KpuWaterCell *grid, int count, const uint8_t *mask = nullptr)
{
    Lane peak{};
    for (int index = 0; index < count; index += 8)
    {
        const Mask active = activeMask(mask, index);
        if (!active)
        {
            continue;
        }
        const auto start = grid + index;
        const Pack cells = transpose({loadPair(start), loadPair(start + 1),
                                      loadPair(start + 2), loadPair(start + 3)});
        const Lane flux = maximum(absValue(cells.normal), absValue(cells.lateral));
        const Mask boundedHeight = less(cells.height, fill(1.e6)) | equal(cells.height, fill(1.e6));
        const Mask boundedBed = less(absValue(cells.bed), fill(1.e6)) | equal(absValue(cells.bed), fill(1.e6));
        const Mask ordered = equal(cells.normal, cells.normal) & equal(cells.lateral, cells.lateral);
        const Mask finite = ordered & less(flux, fill(std::numeric_limits<double>::infinity()));
        const Mask valid = boundedHeight & boundedBed & finite;
        const Mask wet = less(fill(dryDepth), cells.height) & active;
        const Mask dryFlux = less(Lane{}, flux) & static_cast<Mask>(~wet);
        if ((valid & active) != active || (less(cells.height, Lane{}) & active) || (dryFlux & active))
        {
            return -1;
        }
        if (!(less(Lane{}, cells.height) & active))
        {
            continue;
        }
        const Lane speed = _mm512_maskz_div_pd(wet, flux, cells.height);
        const Lane wave = _mm512_maskz_sqrt_pd(active, gravity * cells.height);
        peak = maximum(peak, _mm512_maskz_add_pd(active, speed, wave));
    }
    alignas(64) double result[8];
    _mm512_store_pd(result, peak);
    return *std::max_element(result, result + 8);
}

inline Lane fraction(Pack cell, Flow low, Flow high, double lambda)
{
    const Lane drain = lambda * (maximum(Lane{}, high.mass) - minimum(Lane{}, low.mass));
    const Lane allowed = cell.height * (1 - 8 * std::numeric_limits<double>::epsilon());
    const Mask limitedFlow = less(Lane{}, drain) & ~less(drain, allowed);
    if (!limitedFlow)
    {
        return fill(1);
    }
    return _mm512_mask_div_pd(fill(1), limitedFlow, allowed, drain);
}

inline Flow limit(Flow flux, Lane left, Lane right)
{
    const Lane scale = select(less(Lane{}, flux.mass), left, right);
    flux.mass *= scale;
    flux.normal *= scale;
    flux.lateral *= scale;
    return flux;
}

template<class Bundle>
inline bool commit(const Bundle &strip, int index, Pack state, Flow low, Flow high, Lane pressure, double lambda)
{
    state.height += lambda * (low.mass - high.mass);
    const Lane left = low.normal - low.rightPressure;
    const Lane right = high.normal - high.leftPressure;
    state.normal += lambda * (left - right - pressure);
    state.lateral += lambda * (low.lateral - high.lateral);
    const Lane combined = state.height + state.normal + state.lateral;
    const Mask finite = less(absValue(combined), fill(std::numeric_limits<double>::infinity()));
    if (finite != 255 || less(state.height, Lane{}))
    {
        return false;
    }
    const Mask wet = less(fill(dryDepth), state.height);
    state.normal = masked(wet, state.normal);
    state.lateral = masked(wet, state.lateral);
    strip.store(index, state);
    return true;
}

// 流水线延后一格提交，直到相邻供水单元的限流系数已知。每个面两侧共用完全一致的通量。
template<class Bundle>
inline bool march(const Bundle &strip, int count, double lambda)
{
    Pack active = strip.load(0);
    Pack following = count == 1 ? active : strip.load(1);
    Pack previous = active;
    Pair pair = predictor(previous, active, following, lambda);
    Flow left = interfaceFlux(mirror(pair.low), pair.low);
    left.mass = Lane{};
    Lane previousLimit = fill(1);
    Lane previousPressure{};
    Flow previousLeft{};
    for (int index = 0; index < count; ++index)
    {
        const Pack ahead = index + 2 < count ? strip.load(index + 2) : following;
        const Pair next = predictor(active, following, ahead, lambda);
        const Edge edge = index + 1 < count ? next.low : mirror(pair.high);
        Flow right = interfaceFlux(pair.high, edge);
        if (index + 1 == count)
        {
            right.mass = Lane{};
        }
        const Lane currentLimit = fraction(active, left, right, lambda);
        const Flow shared = index == 0 ? left : limit(left, previousLimit, currentLimit);
        if (index > 0 && !commit(strip, index - 1, previous, previousLeft, shared, previousPressure, lambda))
        {
            return false;
        }
        previousLimit = currentLimit;
        previousPressure = pair.pressure;
        previousLeft = shared;
        previous = active;
        active = following;
        following = ahead;
        pair = next;
        left = right;
    }
    return commit(strip, count - 1, previous, previousLeft, left, previousPressure, lambda);
}

inline bool grouped(KpuWaterCell *const *starts, int stride, int count, double lambda)
{
    return march(Segments{starts, stride}, count, lambda);
}

inline bool sweep(KpuWaterCell *grid, int width, int height, double lambda, bool horizontal)
{
    const int lines = horizontal ? height : width;
    const int count = horizontal ? width : height;
    const int stride = horizontal ? 1 : width;
    const int step = horizontal ? width : 1;
    static_assert(sizeof(KpuWaterCell) == 4 * sizeof(double));
    for (int line = 0; line < lines; line += 8)
    {
        if (!march(Strip{grid + step * line, stride, step}, count, lambda))
        {
            return false;
        }
    }
    return true;
}
} // namespace zenith::water::wide
#pragma GCC pop_options
#endif
