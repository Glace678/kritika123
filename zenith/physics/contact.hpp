// 【模块职责】在接触局部正交系做 De Saxcé 速度增广和精确库仑二阶锥投影。
// 【上游入口与下游输出】两个原生刚体步进器与外部物理桥传入同一组速度、累计冲量，返回新累计冲量。
// 【线程模型与不变量】无共享数据；法向指向分离方向，摩擦冲量长度不超过法向冲量乘摩擦系数。
// 【安全修改指南（供人类与轻量 AI 阅读）】修改投影请跑 tools/zenith_physics_tests/verify.py 的全方位滑行与极锥复核。
#pragma once
#include <algorithm>
#include <array>
#include <cmath>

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
        return std::sqrt(across * across + along * along);
    }
};

// mu 动摩擦系数 friction coefficient [1]。极锥边界的投影是原点而不是负法向冲量。
inline ContactVector projectCone(ContactVector trial, double mu)
{
    const double tangent = trial.slipSpeed();
    if (tangent <= mu * trial.normal)
    {
        return trial;
    }
    if (mu * tangent <= -trial.normal)
    {
        return {};
    }
    const double compression = (trial.normal + mu * tangent) / (1.0 + mu * mu);
    const double scale = mu * compression / tangent;
    return {compression, scale * trial.across, scale * trial.along};
}

// relative 是已施加历史冲量后的真实相对速度 relative velocity [m/s]，relaxation 是步长 [kg]。
// 修正项只作用在法线；去掉它会在沿面滑行时产生伪分离速度。
inline ContactVector contactSweep(ContactVector relative, ContactVector prior, double relaxation, double mu)
{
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
        double upper = 0;
        for (const auto &row : block)
        {
            upper = std::max(upper, std::abs(row[0]) + std::abs(row[1]) + std::abs(row[2]));
        }
        return 1.0 / upper;
    }
};
} // namespace zenith::physics
