// 【模块职责】为 48 kHz 独立声源实现三段 Linkwitz–Riley LR4 和相位补偿的低频分支。
// 【上下游】传输目标→连续左右声压；同一场景未遮挡时三段合成保持平坦幅度但不保证零相移。
// 【不变量】每个实例独占滤波历史；系数停流计算、逐样本无堆分配和外部调用。
// 【修改指南】更改分频后应比较无遮挡与相同几何参考，不要误把双耳频响当墙体损耗。
#pragma once
#include <array>
#include <cmath>
#include "l167_rt_guards.hpp"

namespace zenith::acoustic18 {
struct Biquad {
    double b0{}, b1{}, b2{}, a1{}, a2{}, h1{}, h2{};
    void set(double hz, double q, bool high, double sr = 48000.) noexcept {
        double w = 6.283185307179586 * hz / sr, cs = std::cos(w), alpha = std::sin(w) / (2 * q),
               den = 1 + alpha;
        double scale = high ? (1 + cs) / 2 : (1 - cs) / 2;
        b0 = scale / den;
        b1 = (high ? -2. : 2.) * b0;
        b2 = b0;
        a1 = -2 * cs / den;
        a2 = (1 - alpha) / den;
        h1 = h2 = 0.;
    }
    void reset() noexcept {
        h1 = 0.;
        h2 = 0.;
    }
    double run(double x) noexcept {
        double y = b0 * x + h1;
        h1 = zenith::audio::flush_denormal(b1 * x - a1 * y + h2);
        h2 = zenith::audio::flush_denormal(b2 * x - a2 * y);
        return y;
    }
};
struct Pair {
    double low{}, high{};
};
struct LR4 {
    Biquad l1, l2, h1, h2;
    explicit LR4(double hz) noexcept {
        constexpr double q = .7071067811865475;
        l1.set(hz, q, false);
        l2 = l1;
        h1.set(hz, q, true);
        h2 = h1;
    }
    void reset() noexcept {
        l1.reset();
        l2.reset();
        h1.reset();
        h2.reset();
    }
    Pair split(double x) noexcept { return {l2.run(l1.run(x)), h2.run(h1.run(x))}; }
};
struct ThreeBand {
    LR4 lower{250.}, upper{2200.}, phase{2200.};
    void reset() noexcept {
        lower.reset();
        upper.reset();
        phase.reset();
    }
    double run(double x, const std::array<double, 3>& g) noexcept {
        const auto a = lower.split(x), b = upper.split(a.high), c = phase.split(a.low);
        return (c.low + c.high) * g[0] + b.low * g[1] + b.high * g[2];
    }
};
}  // namespace zenith::acoustic18
