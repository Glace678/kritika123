// 【模块职责】计算单调零过冲五次惯性化和四通道方向相机弹簧，保留连续时间峰值。
// 【上游入口与下游输出】姿态中断给出角偏差与速度；相机宿主给出平移、视场角及瞬时速度变化。
// 【线程模型与不变量】无共享状态，无迭代积分；有限初值成功后才覆盖输出，时间以秒计。
// 【安全修改指南（供人类与轻量 AI 阅读）】不要把极端速度偷偷裁掉，缩短有效窗须回传；帧尾采样不等于区间峰值。
#pragma once
#include <algorithm>
#include <cmath>
#include <numbers>

namespace zenith::motion
{
struct Blend
{
    double value;
    double velocity;
    double acceleration;
    double effective;
};

// 令 s=-vT/x。q=(1-u)^3[1+(3-s)u+c u²]，q'=(1-u)²[-s+(2c+4s-12)u-5cu²]。
// 0<=s<=3 保证括号中三项都不正。3<s<=8 时选 c=2(s-3)，判别式 24(s-3)(s-8)<=0。
// 对更高初速度，在归零后以常零 C² 延拓，不伪造原给定窗内存在单个单调五次式。
// 在 u=.4 的极平点附近，直接相乘会让相邻采样出现舍入反跳。
// 从该点积分同一个二次斜率因子，不修改五次式或有效窗。
inline long double centeredBlend(long double z, long double s)
{
    const long double gap = 8 - s;
    const long double uniform = .6L * gap * z * (.36L + z * (-.6L + z / 3));
    const long double quadratic = 10 * (s - 3) * z * z * z * (.12L + z * (-.3L + .2L * z));
    return .1296L + .01728L * gap - uniform - quadratic;
}

inline bool blend(double x, double v, double window, double elapsed, Blend &out)
{
    if (!(x >= 0 && x <= 1.e6 && v <= 0 && v >= -1.e8))
    {
        return false;
    }
    if (!(window >= 1.e-6 && window <= 60 && elapsed >= 0 && elapsed <= 1.e6))
    {
        return false;
    }
    if (x == 0)
    {
        if (v != 0)
        {
            return false;
        }
        out = {0, 0, 0, window};
        return true;
    }
    const double effective = -v * window > 8 * x ? 8 * x / (-v) : window;
    if (effective < 1.e-12)
    {
        return false;
    }
    if (elapsed > effective)
    {
        out = {0, 0, 0, effective};
        return true;
    }
    const long double s = std::min(8.L, -static_cast<long double>(v) * effective / x);
    const long double c = s > 3 ? 2 * (s - 3) : std::max(0.L, 6 - 3 * s);
    const long double u = static_cast<long double>(elapsed) / effective;
    const long double tail = 1 - u;
    const long double z = u - .4L;
    long double q = tail * tail * tail * (1 + (3 - s + c * u) * u);
    const long double b = 2 * c + 4 * s - 12;
    long double slope = -s + u * (b - 5 * c * u);
    long double curvature = b - 10 * c * u;
    if (s > 3)
    {
        if (std::abs(z) <= .0625L)
        {
            q = centeredBlend(z, s);
        }
        slope = -.6L * (8 - s) - 10 * (s - 3) * z * z;
        curvature = -20 * (s - 3) * z;
    }
    const long double dq = tail * tail * slope;
    const long double ddq = tail * (tail * curvature - 2 * slope);
    out = {double(x * q), double(x * dq / effective), double(x * ddq / effective / effective), effective};
    return true;
}

struct Spring
{
    static constexpr double frequency = 38;
    static constexpr double damping = .58;
    static constexpr double decay = frequency * damping;
    double oscillation = frequency * std::sqrt(1 - damping * damping);
    double step;
    double cosine;
    double sine;

    explicit Spring(double seconds) : step(seconds)
    {
        const double envelope = std::exp(-decay * seconds);
        cosine = envelope * std::cos(oscillation * seconds);
        sine = envelope * std::sin(oscillation * seconds) / oscillation;
    }

    // 恢复力 a=-ω² x-2ζωv。相邻极值逐次衰减，因此比较端点及区间内第一个极值即足够。
    double advance(double &x, double &velocity, double kick) const
    {
        const double start = x;
        const double speed = velocity + kick;
        const double delta = decay * speed + frequency * frequency * start;
        const double phase = speed + decay * start;
        x = cosine * start + sine * phase;
        velocity = cosine * speed - sine * delta;
        double peak = std::abs(start) >= std::abs(x) ? start : x;
        double angle = std::atan2(oscillation * speed, delta);
        if (angle < 0)
        {
            angle += std::numbers::pi;
        }
        const double at = angle / oscillation;
        if (at > 0 && at < step)
        {
            const double wave = start * std::cos(angle) + phase * std::sin(angle) / oscillation;
            const double extreme = std::exp(-decay * at) * wave;
            if (std::abs(extreme) > std::abs(peak))
            {
                peak = extreme;
            }
        }
        return peak;
    }
};
} // namespace zenith::motion
