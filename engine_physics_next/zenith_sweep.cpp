// 【模块职责】连续凸体查询的本地 C 桥，按指定时长采样两侧平移和角运动。
// 【上游入口与下游输出】以自有凸块的局部点集和当前姿态调用，返回接触时刻、保守界及迭代计数。
// 【线程模型与不变量】每次调用独占顶点副本，不写输入，不动态分配，不把未裁决误判为无接触。
// 【安全修改指南（供人类与轻量 AI 阅读）】参数必须是有限米制场景数据，几何界限和容差与独立反例同时校验。
#include "zenith_bridge.h"
#include "../zenith/physics/sweep.hpp"

namespace
{
using namespace zenith::geometry;

Vector read(const double *p)
{
    return {p[0], p[1], p[2]};
}

bool finiteRange(Vector value, double bound)
{
    return std::isfinite(value.dot(value)) && value.maxAbs() <= bound;
}

struct Prepared
{
    std::array<Vector, 256> local;
    Travel motion{};

    bool load(const KpuMovingHull &input, double step)
    {
        if (!input.xyz || input.count == 0 || input.count > local.size())
        {
            return false;
        }
        const Vector position = read(input.center);
        const Vector velocity = read(input.velocity);
        const Vector angular = read(input.angular);
        const Rotation start{input.rotation[0], read(input.rotation + 1)};
        if (!finiteRange(position, 1.e4) || !finiteRange(velocity, 1.e4) || !finiteRange(angular, 1.e3))
        {
            return false;
        }
        if (!(std::abs(start.norm2() - 1.) <= 1.e-5))
        {
            return false;
        }
        double radius = 0;
        for (unsigned i = 0; i < input.count; ++i)
        {
            local[i] = read(input.xyz + 3 * i);
            if (!finiteRange(local[i], 1000.))
            {
                return false;
            }
            radius = std::max(radius, local[i].norm());
        }
        const std::span<const Vector> points{local.data(), input.count};
        motion = {points, position, velocity * step, start.normalized(), angular * step, radius};
        return true;
    }
};
} // namespace

extern "C" int kpu_hull_sweep(const KpuMovingHull *a, const KpuMovingHull *b, double seconds, double skin,
                              KpuSweepResult *result)
{
    if (!a || !b || !result || !(seconds > 0 && seconds <= 1 && skin >= 0 && skin <= 1))
    {
        return -2;
    }
    Prepared left, right;
    if (!left.load(*a, seconds) || !right.load(*b, seconds))
    {
        return -2;
    }
    const auto s = zenith::geometry::sweep(left.motion, right.motion, skin);
    *result = {
        s.fraction, {s.normal.x, s.normal.y, s.normal.z}, {s.point.x, s.point.y, s.point.z},
        s.lower, s.upper, s.advances, s.gjk,
    };
    return s.status;
}
