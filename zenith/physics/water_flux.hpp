// 【模块职责】在不平河床上重构水面和动量，执行 Hancock 半步、Audusse 静水重构与 HLL 通量。
// 【上游入口与下游输出】浅水分向步进器传入相邻单元，取回一个界面共用的质量与动量通量。
// 【线程模型与不变量】不修改输入；每面在两侧只计算一次，静水压与床面源项必须成对使用。
// 【安全修改指南（供人类与轻量 AI 阅读）】更换限制器后运行 tools/zenith_physics_tests/verify.py 的静湖、干岸和行波测试。
#pragma once
#include "../../engine_physics_next/zenith_bridge.h"
#include <algorithm>
#include <cmath>

namespace zenith::water
{
constexpr double gravity = 9.81;
constexpr double dryDepth = 1.e-10;

// MC 受限斜率 monotonized central difference；输入全为等宽网格相邻中心值，量纲与输入一致。
inline double slope(double previous, double center, double next)
{
    const double left = center - previous;
    const double right = next - center;
    if (left * right <= 0)
    {
        return 0;
    }
    const double cap = 2 * std::min(std::abs(left), std::abs(right));
    return std::copysign(std::min(cap, .5 * std::abs(next - previous)), left);
}

struct Side
{
    double surface;
    double bottom;
    double velocity;
    double lateral;
};

struct CellFaces
{
    Side low;
    Side high;
    double pressureSlope;
};

// 河床与水面高程 elevation [m]，法向切向深度通量 discharge [m²/s]。
inline CellFaces flat(const KpuWaterCell &cell)
{
    const double inverse = cell.h > dryDepth ? 1 / cell.h : 0;
    const Side side{cell.h + cell.bed, cell.bed, cell.hu * inverse, cell.hv * inverse};
    return {side, side, 0};
}

// lambda = dt/dx [s/m]；将压强通量梯度与底床源合并为 g * mean(h) * delta(eta)。
// 一阶边界仅用于紧邻干岸或预测深度越界的单元，稳定区域使用二阶时空重构。
inline CellFaces predict(KpuWaterCell previous, KpuWaterCell cell, KpuWaterCell next, double lambda)
{
    const double shallow = std::min({cell.h, previous.h, next.h});
    const double deep = std::max({cell.h, previous.h, next.h});
    if (shallow <= dryDepth || shallow < .25 * deep)
    {
        return flat(cell);
    }
    const double eta = cell.h + cell.bed;
    const double surface = .5 * slope(previous.h + previous.bed, eta, next.h + next.bed);
    const double bottom = .5 * slope(previous.bed, cell.bed, next.bed);
    const double normal = .5 * slope(previous.hu, cell.hu, next.hu);
    const double lateral = .5 * slope(previous.hv, cell.hv, next.hv);
    const double lowDepth = cell.h - (surface - bottom);
    const double highDepth = cell.h + (surface - bottom);
    if (std::min(lowDepth, highDepth) <= .25 * cell.h)
    {
        return flat(cell);
    }
    const double lowSpeed = (cell.hu - normal) / lowDepth;
    const double highSpeed = (cell.hu + normal) / highDepth;
    const double normalChange = lowSpeed * (cell.hu - normal) - highSpeed * (cell.hu + normal);
    const double lateralChange = lowSpeed * (cell.hv - lateral) - highSpeed * (cell.hv + lateral);
    const double predictedHeight = cell.h - lambda * normal;
    if (predictedHeight <= std::abs(surface - bottom) + .25 * cell.h)
    {
        return flat(cell);
    }
    const double pressure = gravity * (2 * surface);
    const double predictedNormal = cell.hu + .5 * lambda * (normalChange - cell.h * pressure);
    const double predictedLateral = cell.hv + .5 * lambda * lateralChange;
    const double inverseLow = 1 / (predictedHeight - (surface - bottom));
    const double inverseHigh = 1 / (predictedHeight + (surface - bottom));
    const double middle = eta - lambda * normal;
    const Side low{middle - surface, cell.bed - bottom,
                   (predictedNormal - normal) * inverseLow, (predictedLateral - lateral) * inverseLow};
    const Side high{middle + surface, cell.bed + bottom,
                    (predictedNormal + normal) * inverseHigh, (predictedLateral + lateral) * inverseHigh};
    return {low, high, predictedHeight * pressure};
}

struct Flux
{
    double mass;
    double normal;
    double lateral;
    double leftPressure;
    double rightPressure;
};

// 同面共享较高底床，先取非负水深，再按原速度重算两侧守恒量，避免干岸负水深。
inline Flux riemann(Side left, Side right)
{
    const double crest = std::max(left.bottom, right.bottom);
    const double low = std::max(0., left.surface - crest);
    const double high = std::max(0., right.surface - crest);
    const double leftPressure = .5 * gravity * low * low;
    const double rightPressure = .5 * gravity * high * high;
    const double leftSpeed = low > dryDepth ? left.velocity : 0;
    const double rightSpeed = high > dryDepth ? right.velocity : 0;
    const double leftMass = leftSpeed * low;
    const double rightMass = rightSpeed * high;
    const double normalLeft = leftMass * leftSpeed + leftPressure;
    const double normalRight = rightMass * rightSpeed + rightPressure;
    if (low == high && leftSpeed == rightSpeed && left.lateral == right.lateral)
    {
        return {leftMass, normalLeft, leftMass * left.lateral, leftPressure, rightPressure};
    }
    const double waveLeft = std::sqrt(gravity * low);
    const double waveRight = std::sqrt(gravity * high);
    const double lower = std::min(leftSpeed - waveLeft, rightSpeed - waveRight);
    const double upper = std::max(leftSpeed + waveLeft, rightSpeed + waveRight);
    if (lower >= 0)
    {
        return {leftMass, normalLeft, leftMass * left.lateral, leftPressure, rightPressure};
    }
    if (upper <= 0)
    {
        return {rightMass, normalRight, rightMass * right.lateral, leftPressure, rightPressure};
    }
    const double reciprocal = 1 / (upper - lower);
    const double transport = lower * upper;
    const double mass = upper * leftMass - lower * rightMass + transport * (high - low);
    const double momentum = upper * normalLeft - lower * normalRight + transport * (rightMass - leftMass);
    const double advection = upper * leftMass * left.lateral - lower * rightMass * right.lateral;
    const double jump = transport * (high * right.lateral - low * left.lateral);
    return {mass * reciprocal, momentum * reciprocal, (advection + jump) * reciprocal,
            leftPressure, rightPressure};
}
} // namespace zenith::water
