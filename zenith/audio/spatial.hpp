// 【模块职责】将单位方向投影到 ACN 排序、单位球面范数的三阶实球谐，用 16 路系数合成双耳最小相位响应。
// 【上游入口与下游输出】准备阶段投影解析耳廓模型；声场更新从方向与距离生成两个短 FIR 和传播延迟。
// 【线程模型与不变量】采样率固定 48 kHz。各模式无堆分配；滤波器分母不含对输入方向的猜测。左为正，前为 X，上为 Z。
// 【安全修改指南（供人类与轻量 AI 阅读）】先跑校准脉冲检查四象限、极点及前后混淆。解析头模不是个体实测耳廓。

#pragma once

#include <algorithm>
#include <array>
#include <cmath>
#include <cstddef>
#include <numbers>

namespace zenith::audio {

constexpr int sample_rate = 48000;
constexpr double sonic = 343.0;
constexpr double radius = 0.0875;
constexpr double pi = std::numbers::pi;
using Channels = std::array<double, 16>;
using Response = std::array<double, 4>;
using EarBasis = std::array<Channels, 4>;

struct Unit {
    double front;
    double left;
    double up;
};

inline Channels harmonics(Unit n) noexcept {
    // 三阶以内伴随勒让德递推在笛卡尔坐标展开；极点不需除以水平长度。
    const auto x = n.front;
    const auto y = n.left;
    const auto z = n.up;
    const auto xx = x * x;
    const auto yy = y * y;
    const auto zz = z * z;
    const auto root3 = std::sqrt(3.0);
    const auto odd = std::sqrt(5.0 / 8.0);
    const auto inner = std::sqrt(3.0 / 8.0);
    const auto mixed = std::sqrt(15.0);
    Channels basis{{
        1.0, y, z, x,
        root3 * x * y, root3 * y * z, 0.5 * (3.0 * zz - 1.0),
        root3 * z * x, 0.5 * root3 * (xx - yy),
        odd * y * (3.0 * xx - yy), mixed * x * y * z, inner * y * (5.0 * zz - 1.0),
        0.5 * z * (5.0 * zz - 3.0), inner * x * (5.0 * zz - 1.0),
        0.5 * mixed * z * (xx - yy), odd * x * (xx - 3.0 * yy)
    }};
    // 上式为 SN3D；按阶乘 sqrt((2l+1)/(4π)) 后，球面积分给出单位阵。
    for (int level = 0; level <= 3; ++level) {
        const auto norm = std::sqrt((2.0 * level + 1.0) / (4.0 * pi));
        const int end = (level + 1) * (level + 1);
        for (int index = level * level; index < end; ++index) {
            basis[index] *= norm;
        }
    }
    return basis;
}

inline Response analytic(Unit direction, double ear) noexcept {
    // 三节 FIR 均为 (1-a)+a z^-1，0<a<1/2，零点严格在单位圆内。
    // 远耳按球形头几何压高频，两节弱方向项描述耳廓。常数为设计参数，不是测量。
    const auto side = ear * direction.left;
    const auto front = direction.front;
    const auto up = direction.up;
    const auto shadow = radius / (4.0 * (radius + sonic / (2.0 * pi * 3000.0)));
    const double factors[] = {
        shadow * (1.0 - side),
        0.10 * (1.0 + 0.65 * up - 0.30 * front + 0.07 * side),
        0.065 * (1.0 - 0.50 * front - 0.40 * up - 0.25 * side)
    };
    Response taps{1.0, 0.0, 0.0, 0.0};
    for (auto amount : factors) {
        for (int index = 3; index > 0; --index) {
            taps[index] += amount * (taps[index - 1] - taps[index]);
        }
        taps[0] *= 1.0 - amount;
    }
    return taps;
}

inline void accumulate(EarBasis& target, Unit n, double ear, double weight) noexcept {
    const auto source = analytic(n, ear);
    const auto basis = harmonics(n);
    for (int tap = 0; tap < 4; ++tap) {
        // 求积的 weight 按单位平均分配；将它还原为立体角权重。
        const auto gain = source[tap] * weight * (4.0 * pi);
        for (int order = 0; order < 16; ++order) {
            target[tap][order] += gain * basis[order];
        }
    }
}

inline EarBasis project(double ear) noexcept {
    // 纬度 4 点 Gauss-Legendre、方位 8 点：目标为三次多项式，乘基后最高六阶。
    const auto spread = 2.0 * std::sqrt(6.0 / 5.0);
    const auto low = std::sqrt((3.0 - spread) / 7.0);
    const auto high = std::sqrt((3.0 + spread) / 7.0);
    const auto inner = (18.0 + std::sqrt(30.0)) / 36.0;
    const auto outer = (18.0 - std::sqrt(30.0)) / 36.0;
    const double nodes[] = {-high, -low, low, high};
    const double weights[] = {outer, inner, inner, outer};
    EarBasis target{};
    for (int row = 0; row < 4; ++row) {
        auto up = nodes[row];
        auto radial = std::sqrt(1.0 - up * up);
        for (int step = 0; step < 8; ++step) {
            auto azimuth = 2.0 * pi * step / 8.0;
            Unit n{radial * std::cos(azimuth), radial * std::sin(azimuth), up};
            accumulate(target, n, ear, weights[row] / 16.0);
        }
    }
    return target;
}

inline Response evaluate(const EarBasis& binaural, Channels directional) noexcept {
    Response taps{};
    for (int tap = 0; tap < 4; ++tap) {
        for (int channel = 0; channel < 16; ++channel) {
            taps[tap] += binaural[tap][channel] * directional[channel];
        }
    }
    return taps;
}

struct Spatial {
    Response left{};
    Response right{};
    double lead{};
    double propagation{};
    double radial{};
    double distance_gain{};
    double air{};
    double air_keep{};
    double air_step{};
};

struct Head {
    EarBasis left = project(1.0);
    EarBasis right = project(-1.0);

    bool configure(Spatial& target, Unit direction, double meters, double speed) const noexcept {
        const double length = std::hypot(direction.front, direction.left, direction.up);
        if (!std::isfinite(length) || !(length > 1e-12)) {
            return false;
        }
        if (!(meters >= 0.25 && meters <= 90.0 && std::abs(speed) <= 90.0)) {
            return false;
        }
        Unit n{direction.front / length, direction.left / length, direction.up / length};
        const auto encoded = harmonics(n);
        const auto lateral = std::clamp(n.left, -1.0, 1.0);
        target.left = evaluate(left, encoded);
        target.right = evaluate(right, encoded);
        target.lead = radius * sample_rate / sonic * (std::asin(lateral) + lateral);
        // 正速度是远离。meters 是控制事件时的发射位置，不是已经听见的旧位置。
        const auto travel = sonic + speed;
        target.propagation = sample_rate * meters / travel;
        target.radial = speed / travel;
        const auto heard_distance = sonic * meters / travel;
        target.distance_gain = 1.0 / std::max(1.0, heard_distance);
        target.air_keep = std::exp(-0.004 * heard_distance);
        target.air_step = std::exp(-0.004 * sonic * target.radial / sample_rate);
        target.air = 1.0 - target.air_keep;
        return true;
    }
};

}
