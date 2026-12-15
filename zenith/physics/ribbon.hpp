// 【模块职责】从动作控制点建立向心 Catmull–Rom 曲线、等弧长子帧和 Bishop 平行输运标架。
// 【上游入口与下游输出】原生 kpu_ribbon 接收局部路径和初始法向，向自有显示管线输出双侧顶点和时间。
// 【线程模型与不变量】每次调用独占临时路径；不使用曲率法向，拐点不翻转，未定义的尖点明确失败。
// 【安全修改指南（供人类与轻量 AI 阅读）】更改弧长积分和最小旋转后核验直线、折返点、S 形、近重合点与高曲率输入。
#pragma once
#include "vectors.hpp"
#include "../../engine_physics_next/zenith_bridge.h"
#include <array>
#include <numbers>
#include <vector>

namespace zenith::motion
{
using physics::Rotation;
using physics::Vector;

inline Vector readPoint(const double *p)
{
    return {p[0], p[1], p[2]};
}

inline void writePoint(double *dst, Vector p)
{
    dst[0] = p.x;
    dst[1] = p.y;
    dst[2] = p.z;
}

inline bool reasonable(Vector value)
{
    return std::isfinite(value.dot(value)) && value.maxAbs() <= 1.e6;
}

inline bool normalize(Vector &v)
{
    const double length = v.norm();
    if (!(length > 1.e-12))
    {
        return false;
    }
    v = v * (1 / length);
    return true;
}

struct Segment
{
    Vector start;
    Vector linear;
    Vector quadratic;
    Vector cubic;
    std::array<double, 9> cumulative{};

    Segment(Vector a, Vector b, Vector c, Vector d) : start(b)
    {
        const Vector first = b - a;
        const Vector delta = c - b;
        const Vector last = d - c;
        const double ab = std::sqrt(first.norm());
        const double bc = std::sqrt(delta.norm());
        const double cd = std::sqrt(last.norm());
        linear = first * (bc / ab) - (c - a) * (bc / (ab + bc)) + delta;
        const Vector end = delta - (d - b) * (bc / (bc + cd)) + last * (bc / cd);
        quadratic = delta * 3 - linear * 2 - end;
        cubic = linear + end - delta * 2;
        for (unsigned i = 0; i < 8; ++i)
        {
            cumulative[i + 1] = cumulative[i] + length(i / 8., (i + 1) / 8.);
        }
    }

    Vector position(double u) const
    {
        return start + (linear + (quadratic + cubic * u) * u) * u;
    }

    Vector derivative(double u) const
    {
        return linear + (quadratic * 2 + cubic * (3 * u)) * u;
    }

    // 五点 Gauss–Legendre 计算局部弧长，变速段不直接把时间当作样条参数。
    double length(double a, double b) const
    {
        const double center = .5 * (a + b);
        const double scale = .5 * (b - a);
        auto pair = [&](double side) {
            return derivative(center - side * scale).norm() + derivative(center + side * scale).norm();
        };
        return scale * (.5688888888888889 * derivative(center).norm()
                      + .4786286704993665 * pair(.5384693101056831)
                      + .2369268850561891 * pair(.9061798459386640));
    }

    double parameter(double distance) const
    {
        if (distance <= 0)
        {
            return 0;
        }
        if (distance >= cumulative.back())
        {
            return 1;
        }
        const auto high = std::lower_bound(cumulative.begin() + 1, cumulative.end(), distance);
        const unsigned i = static_cast<unsigned>(high - cumulative.begin() - 1);
        const double base = i / 8.;
        double lo = base;
        double hi = base + .125;
        const double target = distance - cumulative[i];
        double u = lo + .125 * target / (cumulative[i + 1] - cumulative[i]);
        for (int iter = 0; iter < 24; ++iter)
        {
            const double error = length(base, u) - target;
            if (std::abs(error) <= 1.e-13 * cumulative.back())
            {
                return u;
            }
            if (error < 0)
            {
                lo = u;
            }
            else
            {
                hi = u;
            }
            const double speed = derivative(u).norm();
            const double trial = speed > 1.e-12 ? u - error / speed : lo;
            u = lo < trial && trial < hi ? trial : .5 * (lo + hi);
        }
        return u;
    }
};

struct Bishop
{
    Vector tangent{};
    Vector normal{};

    bool start(Vector direction, Vector up)
    {
        tangent = direction;
        normal = up - tangent * up.dot(tangent);
        if (normalize(normal))
        {
            return true;
        }
        const Vector axis = std::abs(tangent.x) < .75 ? Vector{1, 0, 0} : Vector{0, 1, 0};
        normal = tangent.cross(axis);
        return normalize(normal);
    }

    bool advance(Vector direction)
    {
        const double cosine = std::clamp(tangent.dot(direction), -1., 1.);
        const Vector cross = tangent.cross(direction);
        const Rotation shortest{1 + cosine, cross};
        if (shortest.norm2() <= 1.e-26)
        {
            // 精确反向时最短轴不唯一。保持原法线等价于绕它旋转 π。
            tangent = direction;
        }
        else
        {
            normal = shortest.normalized().apply(normal);
            tangent = direction;
        }
        normal = normal - tangent * normal.dot(tangent);
        return normalize(normal);
    }
};

struct Ribbon
{
    std::vector<Segment> path;
    std::vector<unsigned> keys;
    std::vector<double> cumulative{0};
    std::vector<KpuRibbonSample> samples;

    bool prepare(const double *xyz, unsigned count)
    {
        std::vector<Vector> points;
        for (unsigned i = 0; i < count; ++i)
        {
            const Vector value = readPoint(xyz + i * 3);
            if (!reasonable(value))
            {
                return false;
            }
            if (points.empty() || (points.back() - value).norm() > 1.e-9)
            {
                points.push_back(value);
            }
            keys.push_back(static_cast<unsigned>(points.size() - 1));
        }
        if (points.size() < 2)
        {
            return false;
        }
        path.reserve(points.size() - 1);
        for (unsigned i = 0; i + 1 < points.size(); ++i)
        {
            const auto b = points[i];
            const auto c = points[i + 1];
            const auto a = i == 0 ? b * 2 - c : points[i - 1];
            const auto d = i + 2 == points.size() ? c * 2 - b : points[i + 2];
            path.emplace_back(a, b, c, d);
            cumulative.push_back(cumulative.back() + path.back().cumulative.back());
            if (path.back().linear.norm() < 1.e-12)
            {
                return false;
            }
        }
        return true;
    }

    // 按原始关键帧时间等分；静止区间保持位置，不把停顿移到其他时间。
    double keyDistance(unsigned index, unsigned stride) const
    {
        const auto key = index / stride;
        if (key + 1 == keys.size())
        {
            return cumulative.back();
        }
        const double progress = double(index % stride) / stride;
        const double a = cumulative[keys[key]];
        const double b = cumulative[keys[key + 1]];
        return a + (b - a) * progress;
    }

    bool build(Vector up, unsigned intervals, unsigned rate, double halfWidth, unsigned stride)
    {
        Bishop frame;
        samples.resize(intervals + 1);
        unsigned segment = 0;
        for (unsigned i = 0; i <= intervals; ++i)
        {
            auto &sample = samples[i];
            const double u = double(i) / intervals;
            sample.distance = stride ? keyDistance(i, stride) : u * cumulative.back();
            sample.time = double(i) / rate;
            while (segment + 1 < path.size() && sample.distance > cumulative[segment + 1])
            {
                segment++;
            }
            const auto &part = path[segment];
            const double x = i == intervals ? 1 : part.parameter(sample.distance - cumulative[segment]);
            Vector direction = part.derivative(x);
            if (!normalize(direction) || !(i ? frame.advance(direction) : frame.start(direction, up)))
            {
                return false;
            }
            const double pulse = std::pow(std::max(0., std::sin(std::numbers::pi * u)), .8);
            const double width = halfWidth * (.03125 + .96875 * pulse);
            const auto center = part.position(x);
            writePoint(sample.center, center);
            writePoint(sample.tangent, frame.tangent);
            writePoint(sample.normal, frame.normal);
            writePoint(sample.left, center - frame.normal * width);
            writePoint(sample.right, center + frame.normal * width);
        }
        return true;
    }
};
} // namespace zenith::motion
