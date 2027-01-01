// 【模块职责】用离散 Euler–Poincaré 方程推进自由旋转，保持 SO(3) 与世界角动量。
// 【上游入口与下游输出】Solid、关节及 C 桥传入姿态与主惯量，输出下一步姿态和体坐标角动量。
// 【线程模型与不变量】无全局时钟；牛顿求解失败不提交任何部分步，正反步沿小旋角分支。
// 【安全修改指南（供人类与轻量 AI 阅读）】改雅可比后运行 tools/zenith_physics_tests/verify.py 的 80 位配点真值对账。
#pragma once
#include "vectors.hpp"
#include <limits>
#include <stdexcept>

namespace zenith::physics
{
// A = sin(theta)/theta，B = (1-cos(theta))/theta²。梯度乘子为 2 d/d(theta²)，角度 theta [rad]。
struct Rodrigues
{
    double sinc;
    double cosc;
    double gradSinc;
    double gradCosc;

    static Rodrigues evaluate(double theta2)
    {
        if (theta2 < 1.e-8)
        {
            const double sinc = 1 + theta2 * (-1. / 6 + theta2 * (1. / 120 - theta2 / 5040));
            const double cosc = .5 + theta2 * (-1. / 24 + theta2 * (1. / 720 - theta2 / 40320));
            const double da = -1. / 3 + theta2 * (1. / 30 - theta2 / 840);
            const double db = -1. / 12 + theta2 * (1. / 180 - theta2 / 6720);
            return {sinc, cosc, da, db};
        }
        const double theta = std::sqrt(theta2);
        const double halfSine = std::sin(.5 * theta);
        const double sinc = std::sin(theta) / theta;
        const double cosc = 2 * halfSine * halfSine / theta2;
        if (theta2 < 1.e-4)
        {
            const double da = -1. / 3 + theta2 * (1. / 30 + theta2 * (-1. / 840 + theta2 / 45360));
            const double db = -1. / 12 + theta2 * (1. / 180 + theta2 * (-1. / 6720 + theta2 / 453600));
            return {sinc, cosc, da, db};
        }
        return {sinc, cosc, (std::cos(theta) - sinc) / theta2, (sinc - 2 * cosc) / theta2};
    }
};

// 主惯量 J [kg·m²]，旋转向量 f [rad]。Jd = trace(J) I/2 - J，代入 Rodrigues 展开可得
// vee(F Jd - Jd Fᵀ) = A Jf + B (f × Jf)。下式对这一等价式逐项求导，不采用差分雅可比。
struct EulerPoincare
{
    Vector principal;
    Vector turn;
    Vector weighted;
    Vector skew;
    Rodrigues factors;

    static EulerPoincare at(Vector inertia, Vector rotation)
    {
        const Vector weighted = rotation.scaled(inertia);
        const auto factors = Rodrigues::evaluate(rotation.dot(rotation));
        return {inertia, rotation, weighted, rotation.cross(weighted), factors};
    }
    Vector value() const
    {
        return weighted * factors.sinc + skew * factors.cosc;
    }
    Vector derivative(Vector direction) const
    {
        const Vector massDirection = direction.scaled(principal);
        const Vector mixed = direction.cross(weighted) + turn.cross(massDirection);
        const Vector radial = weighted * factors.gradSinc + skew * factors.gradCosc;
        return massDirection * factors.sinc + mixed * factors.cosc + radial * turn.dot(direction);
    }
    Columns jacobian() const
    {
        return {derivative({1, 0, 0}), derivative({0, 1, 0}), derivative({0, 0, 1})};
    }
};

// 体角动量乘步长 target [kg·m²]。约束每个子步，防止跳至接近 π 的另一根。
inline bool solveTurn(Vector principal, Vector target, Vector &turn)
{
    turn = {target.x / principal.x, target.y / principal.y, target.z / principal.z};
    const double tolerance = 8 * std::numeric_limits<double>::epsilon() * target.maxAbs();
    for (int iteration = 0; iteration < 12; ++iteration)
    {
        const auto equation = EulerPoincare::at(principal, turn);
        const Vector residual = equation.value() - target;
        if (residual.maxAbs() <= tolerance)
        {
            return turn.dot(turn) < .5;
        }
        Vector correction{};
        if (!equation.jacobian().solve(residual, correction))
        {
            return false;
        }
        turn = turn - correction;
    }
    return false;
}

// 指数映射 exponential map [rad]。存储单位四元数而非逐帧累乘有舍入误差的 3×3 矩阵。
inline Rotation exponential(Vector turn)
{
    if (!std::isfinite(turn.x) || !std::isfinite(turn.y) || !std::isfinite(turn.z))
    {
        return {1, {0, 0, 0}};
    }
    const double peak = turn.maxAbs();
    if (!(peak > 0))
    {
        return {1, {0, 0, 0}};
    }
    if (peak <= 1.e150)
    {
        const double halfSquared = .25 * turn.dot(turn);
        const double scale = .5 * Rodrigues::evaluate(halfSquared).sinc;
        return Rotation{std::cos(std::sqrt(halfSquared)), turn * scale}.normalized();
    }
    const Vector scaled{turn.x / peak, turn.y / peak, turn.z / peak};
    const double scaledNorm = scaled.norm();
    if (!std::isfinite(scaledNorm) || !(scaledNorm > 0))
    {
        return {1, {0, 0, 0}};
    }
    const Vector unitAxis = scaled * (1 / scaledNorm);
    const double halfAngle = (.5 * peak) * scaledNorm;
    if (!std::isfinite(halfAngle))
    {
        return {1, {0, 0, 0}};
    }
    return Rotation{std::cos(halfAngle), unitAxis * std::sin(halfAngle)}.normalized();
}

struct Spin
{
    Rotation attitude;
    Vector momentum;

    // 正向更新 R' = R F，Π' = Fᵀ Π；不从保存的世界初值重置动量。
    bool advance(Vector principal, double seconds)
    {
        const double smallest = std::min({principal.x, principal.y, principal.z});
        const double largest = std::max({principal.x, principal.y, principal.z});
        const double sum = principal.x + principal.y + principal.z;
        const double magnitude = momentum.norm();
        if (!(smallest >= 1.e-12 && largest <= 1.e12 && largest <= 1.e6 * smallest && sum >= 2 * largest))
        {
            return false;
        }
        const double bound = magnitude * std::abs(seconds) / smallest;
        if (!(bound <= 256 && std::abs(seconds) <= 1 && std::abs(attitude.norm2() - 1) < 1.e-5))
        {
            return false;
        }
        const int count = std::max(1, int(std::ceil(bound / .32)));
        Spin next{attitude.normalized(), momentum};
        for (int index = 0; index < count; ++index)
        {
            Vector turn{};
            if (!solveTurn(principal, next.momentum * (seconds / count), turn))
            {
                return false;
            }
            const Rotation increment = exponential(turn);
            next.attitude = (next.attitude * increment).normalized();
            next.momentum = increment.inverse().apply(next.momentum);
        }
        *this = next;
        return true;
    }
};

// 房间当前使用标量转动惯量，在无外力矩段 J 和 Π 同比约去；外力矩由接触求解器单独累积。
inline Rotation advanceIsotropic(Rotation current, Vector worldRate, double seconds)
{
    Spin freeBody{current, current.inverse().apply(worldRate)};
    if (!freeBody.advance({1, 1, 1}, seconds))
    {
        throw std::invalid_argument("invalid rotation step");
    }
    return freeBody.attitude;
}
} // namespace zenith::physics
