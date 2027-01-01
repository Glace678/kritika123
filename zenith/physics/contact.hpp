// 【模块职责】在接触局部正交系做 De Saxcé 速度增广和精确库仑二阶锥投影。
// 【上游入口与下游输出】两个原生刚体步进器与外部物理桥传入同一组速度、累计冲量，返回新累计冲量。
// 【线程模型与不变量】无共享数据；法向指向分离方向，摩擦冲量长度不超过法向冲量乘摩擦系数。
// 【安全修改指南（供人类与轻量 AI 阅读）】修改投影请跑 tools/zenith_physics_tests/verify.py 的全方位滑行与极锥复核。
#pragma once
#include <algorithm>
#include <array>
#include <cmath>
#include <limits>

namespace zenith::physics
{
// normal 法向、横纵切向 tangent，速度为 m/s，冲量为 N·s，调用者在同一正交基内读写。
struct ContactVector
{
    double normal;
    double across;
    double along;

    double slipSpeed() const
    {
        return std::hypot(across, along);
    }
};

namespace detail
{
inline bool isFiniteVector(ContactVector v)
{
    return std::isfinite(v.normal) && std::isfinite(v.across) && std::isfinite(v.along);
}

inline ContactVector projectConeBoundary(ContactVector trial, double tangent, double mu)
{
    const double denom = 1.0 + mu * mu;
    const double numerator = trial.normal + mu * tangent;
    if (std::isfinite(denom) && std::isfinite(numerator))
    {
        const double compression = numerator / denom;
        const double scaledComp = mu * compression;
        if (std::isfinite(compression) && std::isfinite(scaledComp))
        {
            const double scale = scaledComp / tangent;
            if (std::isfinite(scale))
            {
                return {compression, scale * trial.across, scale * trial.along};
            }
        }
    }
    double compression = 0.0;
    double scale = 0.0;
    if (mu > 1.0)
    {
        const double invMu = 1.0 / mu;
        const double invDenom = 1.0 / (invMu * invMu + 1.0);
        const double normalScaled = trial.normal * invMu;
        compression = (normalScaled * invMu + tangent * invMu) * invDenom;
        scale = (normalScaled / tangent + 1.0) * invDenom;
    }
    else
    {
        const double invDenom = 1.0 / (1.0 + mu * mu);
        compression = trial.normal * invDenom + (mu * invDenom) * tangent;
        scale = mu * (trial.normal / tangent + mu) * invDenom;
    }
    return {compression, scale * trial.across, scale * trial.along};
}

inline ContactVector projectConeImpl(ContactVector trial, double tangent, double mu)
{
    if (tangent == 0.0)
    {
        return trial.normal >= 0.0 ? trial : ContactVector{};
    }
    const bool inCone =
        trial.normal > 0.0 && (mu > 1.0 ? tangent * (1.0 / mu) <= trial.normal : tangent <= mu * trial.normal);
    if (inCone)
    {
        return trial;
    }
    const bool inPolar =
        trial.normal < 0.0 && (mu > 1.0 ? tangent <= (-trial.normal) * (1.0 / mu) : mu * tangent <= -trial.normal);
    if (inPolar)
    {
        return {};
    }
    return projectConeBoundary(trial, tangent, mu);
}
} // namespace detail

// mu 动摩擦系数 friction coefficient [1]。极锥边界的投影是原点而不是负法向冲量。
inline ContactVector projectCone(ContactVector trial, double mu)
{
    if (!detail::isFiniteVector(trial) || !std::isfinite(mu) || mu < 0.0)
    {
        return {};
    }
    if (mu == 0.0)
    {
        return trial.normal > 0.0 ? ContactVector{trial.normal, 0.0, 0.0} : ContactVector{};
    }
    const double tangent = trial.slipSpeed();
    if (std::isfinite(tangent))
    {
        const ContactVector direct = detail::projectConeImpl(trial, tangent, mu);
        if (detail::isFiniteVector(direct))
        {
            return direct;
        }
    }
    const ContactVector scaled{0.5 * trial.normal, 0.5 * trial.across, 0.5 * trial.along};
    const double halfTangent = scaled.slipSpeed();
    if (!std::isfinite(halfTangent))
    {
        return {};
    }
    const ContactVector half = detail::projectConeImpl(scaled, halfTangent, mu);
    if (!detail::isFiniteVector(half))
    {
        return {};
    }
    const double peak = std::max(half.normal, half.slipSpeed());
    const double limit = std::numeric_limits<double>::max();
    const double factor = (peak > 0.5 * limit) ? (limit / peak) : 2.0;
    const ContactVector rescaled{factor * half.normal, factor * half.across, factor * half.along};
    return detail::isFiniteVector(rescaled) ? rescaled : ContactVector{};
}

// relative 是已施加历史冲量后的真实相对速度 relative velocity [m/s]，relaxation 是步长 [kg]。
// 修正项只作用在法线；去掉它会在沿面滑行时产生伪分离速度。
inline ContactVector contactSweep(ContactVector relative, ContactVector prior, double relaxation, double mu)
{
    if (!detail::isFiniteVector(relative) || !detail::isFiniteVector(prior) || !std::isfinite(relaxation) ||
        relaxation < 0.0 || !std::isfinite(mu) || mu < 0.0)
    {
        return {};
    }
    if (relaxation == 0.0)
    {
        return projectCone(prior, mu);
    }
    const double corrected = relative.normal + mu * relative.slipSpeed();
    const ContactVector trial{
        prior.normal - relaxation * corrected,
        prior.across - relaxation * relative.across,
        prior.along - relaxation * relative.along,
    };
    return projectCone(trial, mu);
}

// 接触坐标下的 Delassus 块 W [1/kg]。各刚体贡献 m⁻¹I + I_rot⁻¹ (|r|²I - rrᵀ)。
// 当前实机接口给出各向同性逆转动惯量 [1/(kg·m²)]，不能当作任意形状的完整张量。
struct Mobility
{
    double block[3][3]{};

    void add(double inverseMass, double inverseInertia, std::array<double, 3> arm)
    {
        const double radius2 = arm[0] * arm[0] + arm[1] * arm[1] + arm[2] * arm[2];
        for (int row = 0; row < 3; ++row)
        {
            block[row][row] += inverseMass + inverseInertia * radius2;
            for (int col = 0; col < 3; ++col)
            {
                block[row][col] -= inverseInertia * arm[row] * arm[col];
            }
        }
    }

    // 对称正定块的最大特征值不大于行绝对值和的最大值，倒数可作局部 PGS 步长。
    double relaxation() const
    {
        double upper = 0.0;
        for (const auto &row : block)
        {
            if (!std::isfinite(row[0]) || !std::isfinite(row[1]) || !std::isfinite(row[2]))
            {
                return 0.0;
            }
            const double rowSum = std::abs(row[0]) + std::abs(row[1]) + std::abs(row[2]);
            if (!std::isfinite(rowSum))
            {
                return 0.0;
            }
            upper = std::max(upper, rowSum);
        }
        if (!std::isfinite(upper) || !(upper > 0.0))
        {
            return 0.0;
        }
        const double step = 1.0 / upper;
        return std::isfinite(step) ? step : 0.0;
    }
};
} // namespace zenith::physics
