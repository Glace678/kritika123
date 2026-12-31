// 【模块职责】为传播时延提供 24 点拉格朗日内插，减小高频声影受相位影响的假起伏。
// 【上游入口与下游输出】物理距离转成采样点。读者从固定大小的历史环提取单个振幅。
// 【线程模型与不变量】只读相位表在音频开始之前生成。所有通道共用；每只耳朵仅持有当前系数。
// 【安全修改指南（供人类与轻量 AI 阅读）】增减阶数时同时复核最短传播时间、环左端、跨周界延迟和高频 ILD。

#pragma once

#include <algorithm>
#include <array>
#include <cmath>
#include <cstddef>

namespace zenith::audio {

inline constexpr unsigned history_size = 32768;
inline constexpr unsigned history_mask = history_size - 1;
inline constexpr unsigned lag_points = 24;
inline constexpr unsigned lag_center = lag_points / 2 - 1;
inline constexpr unsigned phase_count = 1024;
using Kernel = std::array<double, lag_points>;
static_assert((history_size & history_mask) == 0);

// 每个 L_i(x) 的分子都是除第 i 项外的连乘。用左右前缀积而不是除以 x-i，整数点无需特判。
inline Kernel basis(double x, const Kernel& scale) noexcept {
    Kernel weights{};
    double prefix = 1.0;
    for (unsigned i = 0; i < lag_points; ++i) {
        weights[i] = prefix * scale[i];
        prefix *= x - i;
    }
    double suffix = 1.0;
    for (unsigned i = lag_points; i-- > 0;) {
        weights[i] *= suffix;
        suffix *= x - i;
    }
    return weights;
}

struct PhaseTable {
    std::array<Kernel, phase_count + 1> rows{};

    PhaseTable() noexcept {
        Kernel scale{};
        for (unsigned i = 0; i < lag_points; ++i) {
            double denominator = 1.0;
            for (unsigned j = 0; j < lag_points; ++j) {
                if (i != j) {
                    denominator *= double(i) - double(j);
                }
            }
            scale[i] = 1.0 / denominator;
        }
        for (unsigned i = 0; i <= phase_count; ++i) {
            rows[i] = basis(lag_center + double(i) / phase_count, scale);
        }
    }
};

inline const PhaseTable phases;

class FixedDelay {
    unsigned floor{lag_center};
    Kernel weights{};

public:
    constexpr FixedDelay() noexcept {
        weights[lag_center] = 1.0;
    }

    void prepare(double delay) noexcept {
        // 左侧最多读取 11 个更近的样本，右侧还要留出 12 个更旧的样本。
        if (!std::isfinite(delay)) {
            delay = double(lag_center);
        }
        const auto safe = std::clamp(delay, double(lag_center), double(history_size - lag_points));
        floor = static_cast<unsigned>(safe);
        const auto scaled = (safe - floor) * phase_count;
        const auto row = std::min(static_cast<unsigned>(scaled), phase_count - 1U);
        const auto fraction = scaled - row;
        const auto& low = phases.rows[row];
        const auto& high = phases.rows[row + 1];
        for (unsigned i = 0; i < lag_points; ++i) {
            weights[i] = low[i] + (high[i] - low[i]) * fraction;
        }
    }

    double read(const double* ring, unsigned step) const noexcept {
        // 写头倒序移动。历史环尾镜像开头的 23 点，跨周界读取也连续。
        static_assert(lag_points % 4 == 0);
        const unsigned first = (step + floor - lag_center) & history_mask;
        const double* past = ring + first;
        double lanes[4]{};
        for (unsigned i = 0; i < lag_points; i += 4) {
            for (unsigned lane = 0; lane < 4; ++lane) {
                lanes[lane] += weights[i + lane] * past[i + lane];
            }
        }
        return (lanes[0] + lanes[1]) + (lanes[2] + lanes[3]);
    }
};

}
