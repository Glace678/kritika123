// 【模块职责】在高度格的三角剖分上求线段首个接触，施加法向恢复和有界切向摩擦，再推进余时。
// 【上游入口与下游输出】离线粒子系统按帧调用两个 C 函数；每个接触保留碰撞前后的速度及绝对时刻。
// 【线程模型与不变量】每条路径只读高度。越界、初始埋地和无法收敛一律拒绝，绝不把终点推平后当作反弹。
// 【安全修改指南（供人类与轻量 AI 阅读）】坐标为演示器的 Z 向上；剖分须与相机约定的对角线一致。
#include "spark_abi.h"
#include "spark_wide.hpp"
#include <limits>

namespace zenith::sparks
{
namespace
{
constexpr double restitution = .48;
constexpr double friction = .25;

Vector read(const double *input)
{
    return {input[0], input[1], input[2]};
}

void store(double *output, Vector value)
{
    output[0] = value.x;
    output[1] = value.y;
    output[2] = value.z;
}

bool valid(Vector value)
{
    return std::abs(value.x) <= 1.e6 && std::abs(value.y) <= 1.e6 && std::abs(value.z) <= 1.e6;
}

// 沿 u、v、u+v 穿过每一条整数线时分段；其间恰在一个三角平面内，间隙为一次函数。
struct Knots
{
    double start;
    double rate;
    double boundary;
    double fraction = 2.;

    Knots(double value, double speed) : start(value), rate(speed), boundary(0.)
    {
        if (rate != 0.)
        {
            boundary = rate > 0. ? std::floor(start) + 1. : std::ceil(start) - 1.;
            fraction = (boundary - start) / rate;
        }
    }

    void shift(double cut)
    {
        if (fraction <= cut)
        {
            boundary += rate > 0. ? 1. : -1.;
            fraction = (boundary - start) / rate;
        }
    }
};

struct Plane
{
    double x;
    double y;
    double height;
    double sx;
    double sy;

    double at(Vector p) const
    {
        return height + sx * (p.x - x) + sy * (p.y - y);
    }
};

struct Sweep
{
    Vector point;
    Vector normal;
    double t = 1.;
    double corrected = 0.;
    int tests = 0;
};

struct Floor
{
    const ZSparkGround &grid;

    bool ready() const
    {
        const Word w = grid.columns;
        const Word h = grid.rows;
        if (!grid.heights || w < 2 || h < 2 || w > 4096 || h > 4096 || w * h > 4194304)
        {
            return false;
        }
        if (!(grid.dx >= 1.e-5 && grid.depth >= 1.e-5 && grid.dx * w <= 1.e6 && grid.depth * h <= 1.e6))
        {
            return false;
        }
        for (Word i = 0; i < w * h; ++i)
        {
            if (!(std::abs(grid.heights[i]) <= 1.e6))
            {
                return false;
            }
        }
        return true;
    }

    bool inside(Vector p) const
    {
        return p.x >= 0 && p.y >= 0 && p.x <= grid.columns - 1 && p.y <= grid.rows - 1;
    }

    Vector local(Vector point) const
    {
        return {point.x / grid.dx, point.y / grid.depth, point.z};
    }

    Plane surface(Vector p) const
    {
        const Word x = std::min(Word(p.x), grid.columns - 2);
        const Word y = std::min(Word(p.y), grid.rows - 2);
        const float *h = grid.heights + x + y * grid.columns;
        const double a = h[0];
        const double b = h[1];
        const double c = h[grid.columns];
        const double d = h[grid.columns + 1];
        if (p.x - x + (p.y - y) <= 1.)
        {
            return {double(x), double(y), a, b - a, c - a};
        }
        return {double(x + 1), double(y + 1), d, d - c, d - b};
    }

    int impact(Vector start, Vector delta, const Plane &plane, Sweep &hit) const
    {
        const Vector normal{-plane.sx / grid.dx, -plane.sy / grid.depth, 1.};
        hit.normal = normal * (1. / normal.norm());
        hit.point = start + delta * hit.t;
        const Vector at = local(hit.point);
        if (!inside(at) || !(delta.dot(hit.normal) < 0.))
        {
            return -3;
        }
        const double measured = surface(at).at(at);
        const double pad = 32. * std::numeric_limits<double>::epsilon() * std::max(1., std::abs(measured));
        hit.corrected = std::abs(hit.point.z - measured);
        if (hit.corrected > 1.e-8)
        {
            return -3;
        }
        hit.point.z = measured + pad;
        hit.corrected += pad;
        return 1;
    }

    int trace(Vector start, Vector delta, Sweep &hit) const
    {
        const Vector a = local(start);
        const Vector b = local(start + delta);
        if (!inside(a) || !inside(b) || a.z < surface(a).at(a))
        {
            return -2;
        }
        const Vector d = b - a;
        Knots axes[] = {{a.x, d.x}, {a.y, d.y}, {a.x + a.y, d.x + d.y}};
        double from = 0.;
        const Word limit = 2 * (grid.columns + grid.rows) + 4;
        for (Word part = 0; part < limit && from < 1.; ++part)
        {
            const double to = std::min({1., axes[0].fraction, axes[1].fraction, axes[2].fraction});
            if (to > from)
            {
                const auto plane = surface(a + d * (.5 * (from + to)));
                const Vector low = a + d * from;
                const Vector high = to == 1. ? b : a + d * to;
                const double begin = low.z - plane.at(low);
                const double end = high.z - plane.at(high);
                ++hit.tests;
                if (begin < -1.e-8)
                {
                    return -3;
                }
                if (end <= 0. && end < begin)
                {
                    hit.t = from + (to - from) * (std::max(0., begin) / (begin - end));
                    return impact(start, delta, plane, hit);
                }
            }
            for (auto &axis : axes)
            {
                axis.shift(to);
            }
            from = std::max(from, to);
        }
        if (from != 1. || b.z < surface(b).at(b))
        {
            return -3;
        }
        return 0;
    }
};

Vector reflect(Vector v, Vector n)
{
    const double closing = -v.dot(n);
    const Vector tangent = v + n * closing;
    const double speed = tangent.norm();
    const double allowed = friction * (1. + restitution) * closing;
    const double weight = speed > allowed ? (speed - allowed) / speed : 0.;
    return tangent * weight + n * (restitution * closing);
}

struct Batch
{
    const Floor terrain;
    double *events;
    Word capacity;
    Word length = 0;

    int advance(const double *state, double *out, Word index)
    {
        Vector p = read(state);
        Vector v = read(state + 3);
        double remaining = state[6];
        if (!valid(p) || !valid(v) || !(remaining > 0. && remaining <= 1. / 15.))
        {
            return -1;
        }
        Vector last = p;
        const Word first = length;
        int tested = 0;
        double peak = 0.;
        while (remaining > 0.)
        {
            Sweep hit{};
            const Vector delta = v * remaining;
            const int status = terrain.trace(p, delta, hit);
            tested += hit.tests;
            if (status < 0)
            {
                return status;
            }
            if (!status)
            {
                p = p + delta;
                break;
            }
            if (length == capacity || length - first >= 16)
            {
                return -4;
            }
            remaining *= 1. - hit.t;
            peak = std::max(peak, hit.corrected);
            p = hit.point;
            last = p;
            double *entry = events + 14 * length++;
            entry[0] = index;
            entry[1] = state[6] - remaining;
            store(entry + 2, p);
            store(entry + 5, hit.normal);
            store(entry + 8, v);
            v = reflect(v, hit.normal);
            store(entry + 11, v);
        }
        store(out, p);
        store(out + 3, v);
        store(out + 6, last);
        out[9] = length - first;
        out[10] = tested;
        out[11] = peak;
        return 0;
    }
};
} // namespace
} // namespace zenith::sparks

extern "C" int zen_spark_flow(const double *xyz, double *velocity, uint32_t count,
                                       uint32_t seed, double seconds)
{
    using namespace zenith::sparks;
    if (!xyz || !velocity || count == 0 || count > 65536 || !(seconds >= 0. && seconds <= 1.e5))
    {
        return 0;
    }
    Turbulence flow{seed, seconds};
    for (Word i = 0; i < count; ++i)
    {
        const auto p = read(xyz + 3 * i);
        if (!valid(p))
        {
            return 0;
        }
    }
    Word first = 0;
#ifdef ZSP_WIDE_AVAILABLE
    if (count >= 8 && flowWidth() == 8)
    {
        first = count - count % 8;
        wide::batch(xyz, velocity, first, flow);
    }
#endif
    for (Word i = first; i < count; ++i)
    {
        store(velocity + 3 * i, flow.velocity(read(xyz + 3 * i)));
    }
    return 1;
}

extern "C" int zen_spark_step(const ZSparkGround *ground, const double *states, uint32_t count,
                                       double *out, double *events, uint32_t eventCapacity)
{
    using namespace zenith::sparks;
    if (!ground || !states || !out || !events || count == 0 || count > 65536 || eventCapacity > 1048576)
    {
        return -1;
    }
    Batch batch{{*ground}, events, eventCapacity};
    if (!batch.terrain.ready())
    {
        return -1;
    }
    for (Word i = 0; i < count; ++i)
    {
        const int status = batch.advance(states + 7 * i, out + 12 * i, i);
        if (status < 0)
        {
            return status;
        }
    }
    return int(batch.length);
}
