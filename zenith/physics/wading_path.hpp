// 【模块职责】把局部足底轨迹精确切分到单层方格与水柱区间，生成可复算的湿润与浸入时间。
// 【上游入口与下游输出】输入单步直线段、方格尺度和有符号底高，依时间顺序访问有证据的水柱。
// 【线程模型与不变量】状态全在调用栈上。网格外和掩码缺口无水，无限延长的足迹不截到最近岸点。
// 【安全修改指南（供人类与轻量 AI 阅读）】改变足底形状后须改积分和独立对照；不能只对终点采样。
#pragma once
#include "shallow_water.hpp"
#include "vectors.hpp"

namespace zenith::water::wading
{
using physics::Vector;
constexpr double density = 1000.;
constexpr double surfaceTension = .072;
constexpr unsigned limit = 8;
static_assert(sizeof(KpuFootPath) == 64 && sizeof(KpuFootExchange) == 152);

struct Exposure
{
    double duration = 0.;
    double integral = 0.;
    double at = 0.;
    bool surface = false;

    static double overlap(double y, double bed, double top, double thickness)
    {
        const double depth = std::min(y + thickness, top) - std::max(y, bed);
        return std::clamp(depth / thickness, 0., 1.);
    }

    static void insertCrossing(double (&cuts)[6], int &count, double crossing)
    {
        int position = count++;
        while (position > 0 && cuts[position - 1] > crossing)
        {
            cuts[position] = cuts[position - 1];
            --position;
        }
        cuts[position] = crossing;
    }

    void sample(double low, double high, double y, double dy, double radius, const KpuWaterCell &cell)
    {
        const double base = cell.bed;
        const double top = base + cell.h;
        const double thickness = 2. * radius;
        double cuts[6]{low, high};
        int count = 2;
        if (dy != 0.)
        {
            for (double height : {base - thickness, base, top - thickness, top})
            {
                const double t = (height - y) / dy;
                if (t > low && t < high)
                {
                    insertCrossing(cuts, count, t);
                }
            }
        }
        for (int j = 1; j < count; ++j)
        {
            const double mid = .5 * (cuts[j - 1] + cuts[j]);
            const double height = y + dy * mid;
            const double weight = overlap(height, base, top, thickness);
            if (cuts[j] > cuts[j - 1] && weight > 0.)
            {
                // 四个拐点之间为线性函数，中点求积精确。
                const bool touches = height + thickness >= top;
                if (duration == 0. || (!surface && touches))
                {
                    at = mid;
                }
                surface |= touches;
                duration += cuts[j] - cuts[j - 1];
                integral += weight * (cuts[j] - cuts[j - 1]);
            }
        }
    }
};

struct Foot
{
    Vector position;
    Vector delta;
    Vector initial;
    Vector velocity;
    double radius;
    double mass;

    bool begin(const KpuFootPath &path, double dt)
    {
        position = {path.start[0], path.start[1], path.start[2]};
        const Vector finish{path.finish[0], path.finish[1], path.finish[2]};
        delta = finish - position;
        velocity = delta * (1. / dt);
        initial = velocity;
        radius = path.radius;
        mass = path.mass;
        const bool shape = radius >= .01 && radius <= .5 && mass >= .1 && mass <= 2000.;
        return shape && position.dot(position) <= 1.e12 && velocity.dot(velocity) <= 100. * 100.;
    }
};

struct Layer
{
    KpuWaterCell *data;
    const uint8_t *mask;
    int width;
    int height;
    double spacing;
    double dt;

    bool wet(int i) const
    {
        return mask[i] && data[i].h > dryDepth;
    }

    int locate(Vector p) const
    {
        const double x = p.x / spacing;
        const double z = p.z / spacing;
        if (!(x >= 0. && z >= 0. && x < width && z < height))
        {
            return -1;
        }
        return int(x) + width * int(z);
    }

    double surface(int i) const
    {
        return data[i].h + data[i].bed;
    }

    bool across(int i, int stride, int offset) const
    {
        const int col = i % width;
        const int row = i / width;
        const int next = stride == 1 ? col + offset : row + offset;
        const int size = stride == 1 ? width : height;
        return next >= 0 && next < size && wet(i + stride * offset);
    }

    double gradient(int i, int stride) const
    {
        const bool a = across(i, stride, -1);
        const bool b = across(i, stride, 1);
        if (!a && !b)
        {
            return 0.;
        }
        const int right = b ? i + stride : i;
        const int left = a ? i - stride : i;
        return (surface(right) - surface(left)) / ((a + b) * spacing);
    }

    void sample(int i, KpuFootExchange &out) const
    {
        Vector normal{0., 1., 0.};
        if (i >= 0)
        {
            out.probe[1] = surface(i);
            if (wet(i))
            {
                normal = {-gradient(i, 1), 1., -gradient(i, width)};
                normal = normal * (1. / normal.norm());
            }
        }
        out.normal[0] = normal.x;
        out.normal[1] = normal.y;
        out.normal[2] = normal.z;
    }
};

struct Partition
{
    double fractions[2 * maxSize + 4]{0., 1.};
    int count = 2;

    void add(double start, double delta, int cells, double spacing)
    {
        if (delta == 0.)
        {
            return;
        }
        for (int i = 0; i <= cells; ++i)
        {
            const double t = (i * spacing - start) / delta;
            if (t > 0. && t < 1.)
            {
                fractions[count++] = t;
            }
        }
    }

    void split(const Foot &foot, const Layer &layer)
    {
        add(foot.position.x, foot.delta.x, layer.width, layer.spacing);
        add(foot.position.z, foot.delta.z, layer.height, layer.spacing);
        std::sort(fractions, fractions + count);
    }
};
} // namespace zenith::water::wading
