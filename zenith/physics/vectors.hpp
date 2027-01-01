// 【模块职责】提供双精度欧氏向量、列矩阵和单位四元数，为旋转与场景几何共用。
// 【上游入口与下游输出】从刚体或相机接收世界与局部向量，输出正交变换和三维线性方程的解。
// 【线程模型与不变量】无分配、无共享状态；列向量右乘，四元数实部在前。
// 【安全修改指南（供人类与轻量 AI 阅读）】变更乘法顺序前运行 tools/zenith_physics_tests/verify.py 核对角动量。
#pragma once
#include <algorithm>
#include <cmath>

namespace zenith::physics
{
struct Vector
{
    double x;
    double y;
    double z;

    Vector operator+(Vector other) const
    {
        return {x + other.x, y + other.y, z + other.z};
    }
    Vector operator-(Vector other) const
    {
        return {x - other.x, y - other.y, z - other.z};
    }
    Vector operator*(double factor) const
    {
        return {x * factor, y * factor, z * factor};
    }
    Vector scaled(Vector axes) const
    {
        return {x * axes.x, y * axes.y, z * axes.z};
    }
    double dot(Vector other) const
    {
        return x * other.x + y * other.y + z * other.z;
    }
    Vector cross(Vector other) const
    {
        return {y * other.z - z * other.y, z * other.x - x * other.z, x * other.y - y * other.x};
    }
    double norm() const
    {
        return std::sqrt(dot(*this));
    }
    double maxAbs() const
    {
        return std::max({std::abs(x), std::abs(y), std::abs(z)});
    }
};

struct Columns
{
    Vector first;
    Vector second;
    Vector third;

    // 三阶雅可比 Jacobian [kg·m²/rad]，用列的伴随三重积求解，不显式构造逆矩阵。
    bool solve(Vector residual, Vector &result) const
    {
        const Vector cofactor = second.cross(third);
        const double volume = first.dot(cofactor);
        if (!std::isfinite(volume) || std::abs(volume) < 1.e-60)
        {
            return false;
        }
        result = {
            residual.dot(cofactor) / volume,
            residual.dot(third.cross(first)) / volume,
            residual.dot(first.cross(second)) / volume,
        };
        return std::isfinite(result.norm());
    }
};

struct Rotation
{
    double scalar = 1;
    Vector axis{};

    Rotation inverse() const
    {
        return {scalar, axis * -1};
    }
    Rotation operator*(Rotation other) const
    {
        const Vector imag = axis * other.scalar + other.axis * scalar + axis.cross(other.axis);
        return {scalar * other.scalar - axis.dot(other.axis), imag};
    }
    Vector apply(Vector value) const
    {
        return value + axis.cross(value * scalar + axis.cross(value)) * 2;
    }
    double norm2() const
    {
        return scalar * scalar + axis.dot(axis);
    }
    Rotation normalized() const
    {
        if (!std::isfinite(scalar) || !std::isfinite(axis.x) || !std::isfinite(axis.y) || !std::isfinite(axis.z))
        {
            return {1, {0, 0, 0}};
        }
        const double squared = norm2();
        if (std::isfinite(squared) && squared >= 1.e-300)
        {
            const double scale = 1 / std::sqrt(squared);
            return {scalar * scale, axis * scale};
        }
        const double peak = std::max(std::abs(scalar), axis.maxAbs());
        if (!std::isfinite(peak) || !(peak > 0))
        {
            return {1, {0, 0, 0}};
        }
        const double unitScalar = scalar / peak;
        const Vector unitAxis{axis.x / peak, axis.y / peak, axis.z / peak};
        const double scaledNorm = std::sqrt(unitScalar * unitScalar + unitAxis.dot(unitAxis));
        if (!std::isfinite(scaledNorm) || !(scaledNorm > 0))
        {
            return {1, {0, 0, 0}};
        }
        const double inv = 1 / scaledNorm;
        return {unitScalar * inv, unitAxis * inv};
    }
    Columns matrix() const
    {
        return {apply({1, 0, 0}), apply({0, 1, 0}), apply({0, 0, 1})};
    }
};
} // namespace zenith::physics
