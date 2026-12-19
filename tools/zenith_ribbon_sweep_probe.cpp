// 【模块职责】在真实的原生刀光生成路径上测量一万条高速三维 S 形扫掠。
// 【上游入口与下游输出】链接可信冷编的物理动态库，输出逐条的速度、转角和拓扑余量。
// 【线程模型与不变量】每个进程独立种子；输出所有轨迹，不因测量失败而跳过个别样本。
// 【安全修改指南】折线交叉用投影分割证书判定；不将本探针等同于原版游戏实机回放。
#include "zenith_bridge.h"
#include <algorithm>
#include <array>
#include <cmath>
#include <cstdint>
#include <bit>
#include <fstream>
#include <iomanip>
#include <iostream>
#include <limits>
#include <numbers>
#include <random>
#include <stdexcept>
#include <string>

namespace
{
constexpr unsigned rate = 240;
constexpr unsigned keyRate = 60;
constexpr unsigned pointCount = 7;
constexpr unsigned frames = (pointCount - 1) * rate / keyRate;
constexpr unsigned count = 10000;
constexpr double deg = 180 / std::numbers::pi;

using V = std::array<double, 3>;
using Q = std::array<double, 2>;
using Samples = std::array<KpuRibbonSample, frames + 1>;

V load(const double *a)
{
    return {a[0], a[1], a[2]};
}

V add(V a, V b)
{
    return {a[0] + b[0], a[1] + b[1], a[2] + b[2]};
}

V scale(V a, double f)
{
    return {a[0] * f, a[1] * f, a[2] * f};
}

double dot(V a, V b)
{
    return a[0] * b[0] + a[1] * b[1] + a[2] * b[2];
}

V cross(V a, V b)
{
    return {a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0]};
}

double norm(V a)
{
    return std::sqrt(dot(a, a));
}

Q project(V a, V x, V z)
{
    return {dot(a, x), dot(a, z)};
}

double twiceArea(Q a, Q b, Q c)
{
    return (b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0]);
}

struct Fixture
{
    V x;
    V z;
    V up;
    double half;
    std::array<double, pointCount * 3> keys;
};

double uniform(std::mt19937_64 &random)
{
    return static_cast<double>(random() >> 11U) * 0x1.0p-53;
}

Fixture fixture(std::mt19937_64 &random)
{
    const double azimuth = 2 * std::numbers::pi * uniform(random);
    const double pitch = 2.7 * uniform(random) - 1.35;
    const double twist = 2 * std::numbers::pi * uniform(random);
    const double horizontal = std::cos(pitch);
    const V x{std::cos(azimuth) * horizontal, std::sin(azimuth) * horizontal, std::sin(pitch)};
    const V flat{-std::sin(azimuth), std::cos(azimuth), 0.};
    const V high = cross(x, flat);
    const V y = add(scale(flat, std::cos(twist)), scale(high, std::sin(twist)));
    const V z = cross(x, y);
    const double tilt = .12 * uniform(random) - .06;
    const V up = add(scale(z, std::cos(tilt)), scale(y, std::sin(tilt)));
    const double distance = .82 + 1.36 * uniform(random);
    const double wave = distance * (.085 + .12 * uniform(random));
    const double depth = distance * (.001 + .005 * uniform(random));
    const double dither = .08 * uniform(random) - .04;
    const V base{1.7 * uniform(random), -1.3 * uniform(random), .5 * uniform(random)};
    Fixture result{x, z, up, .008 + .026 * uniform(random), {}};
    for (unsigned k = 0; k < pointCount; ++k)
    {
        const double t = double(k) / (pointCount - 1);
        const double angle = 2 * std::numbers::pi * t;
        const auto local = add(scale(x, distance * (t + dither * std::sin(angle))),
                               scale(y, wave * std::sin(angle)));
        const auto key = add(base, add(local, scale(z, depth * (1 - std::cos(angle)))));
        std::copy(key.begin(), key.end(), result.keys.begin() + k * 3);
    }
    return result;
}

struct Geometry
{
    std::array<Q, frames + 1> left;
    std::array<Q, frames + 1> right;
};

Geometry geometry(const Samples &samples, const Fixture &source)
{
    Geometry result{};
    for (unsigned i = 0; i <= frames; ++i)
    {
        result.left[i] = project(load(samples[i].left), source.x, source.z);
        result.right[i] = project(load(samples[i].right), source.x, source.z);
    }
    return result;
}

// 每个横截面把先后所有角点分到不同开半平面。非相邻三角面因此不能交叉。
double partition(const Geometry &model)
{
    double margin = std::numeric_limits<double>::infinity();
    for (unsigned i = 0; i <= frames; ++i)
    {
        for (unsigned j = i + 1; j <= frames; ++j)
        {
            const auto l = model.left[i];
            const auto r = model.right[i];
            const auto a = model.left[j];
            const auto b = model.right[j];
            margin = std::min({margin, -twiceArea(l, r, a), -twiceArea(l, r, b),
                               twiceArea(a, b, l), twiceArea(a, b, r)});
        }
    }
    return margin;
}

// 三角对角线两侧符号必须相反，避免同一面板内倒折或外轮廓自交。
double panels(const Geometry &model)
{
    double margin = std::numeric_limits<double>::infinity();
    for (unsigned i = 1; i <= frames; ++i)
    {
        const auto l = model.left[i - 1];
        const auto r = model.right[i - 1];
        const auto a = model.left[i];
        const auto b = model.right[i];
        margin = std::min({margin, twiceArea(l, b, r), -twiceArea(l, b, a),
                           -twiceArea(r, a, l), twiceArea(r, a, b)});
    }
    return margin;
}

struct Motion
{
    double roll = 0.;
    double raw = 0.;
    double speed = std::numeric_limits<double>::infinity();
    double frameError = 0.;
    double tangentTurn = 0.;
};

V transported(V a, V b, V n)
{
    const V axis = cross(a, b);
    const double denom = 1 + dot(a, b);
    if (denom <= .001)
    {
        throw std::runtime_error("degenerate neighboring tangents");
    }
    const V offset = cross(axis, n);
    return add(add(n, offset), scale(cross(axis, offset), 1 / denom));
}

double error(const KpuRibbonSample &frame, unsigned position, V t, V n)
{
    const auto left = load(frame.left);
    const auto right = load(frame.right);
    const auto center = load(frame.center);
    const auto mid = scale(add(left, right), .5);
    const auto chord = add(right, scale(left, -1));
    const double across = dot(chord, n);
    const double localScale = std::max({1., norm(left), norm(right)});
    const double roundoff = 32 * std::numeric_limits<double>::epsilon() * localScale;
    // 使用世界坐标的舍入预算核对边向量；不能在收尖处除以极短宽度。
    if (!(across > 0.) || !(norm(add(chord, scale(n, -across))) <= roundoff))
    {
        throw std::runtime_error("invalid or nonaligned left/right ribbon edge");
    }
    return std::max({std::abs(norm(t) - 1.), std::abs(norm(n) - 1.), std::abs(dot(t, n)),
                     std::abs(frame.time - double(position) / rate), norm(add(mid, scale(center, -1)))});
}

double angle(V a, V b)
{
    return deg * std::atan2(norm(cross(a, b)), dot(a, b));
}

Motion motion(const Samples &rows)
{
    Motion result{};
    for (unsigned k = 0; k <= frames; ++k)
    {
        const auto t = load(rows[k].tangent);
        const auto n = load(rows[k].normal);
        result.frameError = std::max(result.frameError, error(rows[k], k, t, n));
        if (k == 0)
        {
            continue;
        }
        const auto last = load(rows[k - 1].tangent);
        const auto old = load(rows[k - 1].normal);
        result.tangentTurn = std::max(result.tangentTurn, angle(last, t));
        result.roll = std::max(result.roll, angle(transported(last, t, old), n));
        result.raw = std::max(result.raw, angle(old, n));
        const double speed = (rows[k].distance - rows[k - 1].distance) * rate;
        result.speed = std::min(result.speed, speed);
    }
    return result;
}

bool verified(const Motion &move, double split, double face)
{
    return split > 1.e-7 && face > 1.e-7 && move.speed > 6. && move.tangentTurn > 5.
           && move.roll < 3.5 && move.raw < 3.5 && move.frameError < 1.e-12;
}

bool checks(const Geometry &good)
{
    auto split = good;
    // Exchange stations, preserving the first/last station and therefore the silhouette endpoints.
    std::swap(split.left[7], split.left[12]);
    std::swap(split.right[7], split.right[12]);
    auto folded = good;
    std::swap(folded.left[7], folded.right[7]);
    return partition(split) < 0. && panels(folded) < 0.;
}

void receipt(unsigned i, const Motion &move, double split, double face, bool pass)
{
    std::cout << i << '\t' << move.speed << '\t' << move.tangentTurn << '\t'
              << move.roll << '\t' << move.raw << '\t' << move.frameError << '\t'
              << split << '\t' << face << '\t' << pass << '\n';
}

void trace(std::ofstream &raw, const Fixture &source, const Samples &rows)
{
    static_assert(std::endian::native == std::endian::little);
    static_assert(sizeof(KpuRibbonSample) == 17 * sizeof(double));
    raw.write(reinterpret_cast<const char *>(source.x.data()), sizeof(V));
    raw.write(reinterpret_cast<const char *>(source.z.data()), sizeof(V));
    raw.write(reinterpret_cast<const char *>(rows.data()), sizeof(rows));
    if (!raw)
    {
        throw std::runtime_error("native ribbon trace write failed");
    }
}

bool run(unsigned seed, std::ofstream &raw)
{
    std::mt19937_64 random(seed);
    unsigned failed = 0;
    for (unsigned i = 0; i < count; ++i)
    {
        const auto source = fixture(random);
        Samples rows{};
        const auto actual = kpu_ribbon_keys(source.keys.data(), pointCount, source.up.data(), rate,
                                            keyRate, source.half, rows.data(), rows.size());
        if (!actual)
        {
            throw std::runtime_error("production ribbon rejected generated trajectory");
        }
        if (raw.is_open())
        {
            trace(raw, source, rows);
        }
        const auto model = geometry(rows, source);
        const auto move = motion(rows);
        if (i == 0 && !checks(model))
        {
            throw std::runtime_error("negative controls not rejected");
        }
        const double split = partition(model);
        const double face = panels(model);
        const bool pass = verified(move, split, face);
        receipt(i, move, split, face, pass);
        failed += !pass;
    }
    return failed == 0;
}
}

int main(int argc, char **argv)
{
    if (argc != 2 && argc != 3)
    {
        return 2;
    }
    try
    {
        std::cout << std::setprecision(17);
        std::ofstream raw;
        if (argc == 3)
        {
            raw.open(argv[2], std::ios::binary | std::ios::out);
            if (!raw)
            {
                return 4;
            }
        }
        if (!run(static_cast<unsigned>(std::stoul(argv[1])), raw))
        {
            return 1;
        }
        return 0;
    }
    catch (const std::exception &e)
    {
        std::cerr << e.what() << '\n';
        return 3;
    }
}
