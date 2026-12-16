// 【模块职责】浅水求解后的渲染/刚体读出投影。不会改变守恒网格、泡沫公式或喷溅顺序。
// 【上游入口与下游输出】Water 步进后读守恒格，写出水面、水深、双向动量和泡沫。
// 【线程模型与不变量】单一调用者；每个输出数组独占，源格不写，末尾不足八格走标量。
// 【安全修改指南】以 make projection_check 对照字节等价，禁止交换同值优先级或启用 FMA 收缩。
#pragma once
#include "../zenith/physics/shallow_water.hpp"
#include <cstddef>
#include <cstdint>

namespace zenith::water::projection
{
struct Output
{
    float *surface, *depth, *normal, *lateral, *foam;
};

inline unsigned scalar(const KpuWaterCell *cells, Output out, int count, float scale)
{
    unsigned wet = 0;
    for (int k = 0; k < count; ++k)
    {
        const auto &cell = cells[k];
        const bool covered = cell.h > dryDepth;
        const float surface = covered ? float(cell.h + cell.bed) : 0;
        const float motion = std::abs(surface - out.surface[k]) * scale;
        out.foam[k] = std::max(0.f, std::max(out.foam[k] * .975f - .0001f, motion * 1.8f - .009f));
        out.surface[k] = surface;
        out.depth[k] = float(cell.h);
        out.normal[k] = float(cell.hu);
        out.lateral[k] = float(cell.hv);
        wet += covered;
    }
    return wet;
}

#ifdef ZENITH_WATER_X86
#pragma GCC push_options
#pragma GCC target("avx2,avx512f,avx512dq,popcnt")
inline __m256 toCellOrder(wide::Lane x)
{
    const auto lanes = _mm256_setr_epi32(0, 4, 1, 5, 2, 6, 3, 7);
    return _mm256_permutevar8x32_ps(_mm512_maskz_cvtpd_ps(255, x), lanes);
}
inline unsigned vector8(const KpuWaterCell *cells, Output out, int count, float scale)
{
    static_assert(sizeof(KpuWaterCell) == sizeof(double) * 4);
    static_assert(offsetof(KpuWaterCell, h) == 0 && offsetof(KpuWaterCell, hu) == 8 &&
                  offsetof(KpuWaterCell, hv) == 16 && offsetof(KpuWaterCell, bed) == 24);
    const auto threshold = _mm512_set1_pd(dryDepth);
    const auto rate = _mm256_set1_ps(scale);
    const auto zero = _mm256_setzero_ps();
    const auto sign = _mm256_set1_ps(-0.f);
    const auto decayMul = _mm256_set1_ps(.975f);
    const auto decaySub = _mm256_set1_ps(.0001f);
    const auto motionMul = _mm256_set1_ps(1.8f);
    const auto motionSub = _mm256_set1_ps(.009f);
    unsigned wet = 0;
    for (int k = 0; k < count; k += 8)
    {
        const auto *p = cells + k;
        // 连续两格读成一条寄存器；老 transpose 产生 0,2,4,6,1,3,5,7。
        const wide::Pack v = wide::transpose({_mm512_loadu_pd(&p[0].h), _mm512_loadu_pd(&p[2].h),
                                             _mm512_loadu_pd(&p[4].h), _mm512_loadu_pd(&p[6].h)});
        const auto covered = _mm512_cmp_pd_mask(v.height, threshold, _CMP_GT_OQ);
        const auto surface = toCellOrder(_mm512_maskz_add_pd(covered, v.height, v.bed));
        const auto difference = _mm256_sub_ps(surface, _mm256_loadu_ps(out.surface + k));
        const auto motion = _mm256_mul_ps(_mm256_andnot_ps(sign, difference), rate);
        const auto previous = _mm256_sub_ps(_mm256_mul_ps(_mm256_loadu_ps(out.foam + k), decayMul), decaySub);
        const auto fresh = _mm256_sub_ps(_mm256_mul_ps(motion, motionMul), motionSub);
        // MAXPS 在相等/无序时选择第二个参数，故反排以复现 std::max 的第一个参数优先语义。
        const auto foam = _mm256_max_ps(_mm256_max_ps(fresh, previous), zero);
        _mm256_storeu_ps(out.foam + k, foam);
        _mm256_storeu_ps(out.surface + k, surface);
        _mm256_storeu_ps(out.depth + k, toCellOrder(v.height));
        _mm256_storeu_ps(out.normal + k, toCellOrder(v.normal));
        _mm256_storeu_ps(out.lateral + k, toCellOrder(v.lateral));
        wet += static_cast<unsigned>(_mm_popcnt_u32(covered));
    }
    return wet;
}
#pragma GCC pop_options
#endif

// 调用前水核成功；五组独立输出数组互不重叠，保持原始投影的规范顺序和浮点规则。
inline unsigned apply(const KpuWaterCell *cells, Output out, int count, float scale)
{
#ifdef ZENITH_WATER_X86
    if (count >= 8 && denseLanes() == 8 && __builtin_cpu_supports("popcnt") &&
        (_mm_getcsr() & 0x1f80u) == 0x1f80u)
    {
        const int full = count & ~7;
        const unsigned wet = vector8(cells, out, full, scale);
        return wet + scalar(cells + full, {out.surface + full, out.depth + full, out.normal + full,
                                          out.lateral + full, out.foam + full}, count - full, scale);
    }
#endif
    return scalar(cells, out, count, scale);
}
} // namespace zenith::water::projection
