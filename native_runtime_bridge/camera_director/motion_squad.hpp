// 【模块职责】对四个姿态构造 Shoemake SQUAD 曲线，在密切空间和世界坐标同时限制镜头的角加加速度。
// 【上游入口与下游输出】kpu_camera_shot 一次创建只读曲线，逐段检验可见通道；kpu_camera_sample 按秒取样。
// 【线程模型与不变量】约束针对整条连续曲线，不以 60Hz 采样代替上界。只可延长片长，不可压缩安全时长。
// 【安全修改指南（供人类与轻量 AI 阅读）】人体感受未由数学上界证明；分支不唯一和遮挡都必须显式拒绝。
#pragma once
#include "dual_focus_framing.hpp"
#include "shot_duration.hpp"
#include "../../zenith/physics/rotation.hpp"

namespace zenith::cinema
{
using physics::Rotation;
using physics::exponential;

inline Vector logTurn(Rotation relative)
{
    if (relative.scalar < 0)
    {
        relative.scalar = -relative.scalar;
        relative.axis = relative.axis * -1.;
    }
    const double sine = relative.axis.norm();
    if (sine < 1.e-12)
    {
        return relative.axis * 2.;
    }
    return relative.axis * (2 * std::atan2(sine, relative.scalar) / sine);
}

struct Rates
{
    double first;
    double second;
    double third;

    // 右雅可比是旋转矩阵在 [0,1] 上的平均，谱范数 ≤ 1。沿路径的前两阶导数上界为
    // |x'|/2、|x''|/2 + |x'|²/3，对 w = Jr(x) x' 求导两次即得下式。
    Rates angular() const
    {
        const double acceleration = second + .5 * first * first;
        const double jerk = third + 1.5 * first * second + first * first * first / 3.;
        return {first, acceleration, jerk};
    }

    // 反过来从体角速度及其导数反推旋转对数的三阶导数界；逆雅可比界单调至 π。
    Rates logarithmic(double theta) const
    {
        const double h = .5 * theta;
        const double scale = h < 1.e-6 ? 1.000000000001 : h / std::sin(h);
        const double r = scale * first;
        const double s = scale * (second + .5 * r * r);
        const double t = scale * (third + 1.5 * r * s + r * r * r / 3.);
        return {r, s, t};
    }

    double compose(Rates clock) const
    {
        const double cube = clock.first * clock.first * clock.first;
        return third * cube + 3 * second * clock.first * clock.second + first * clock.third;
    }
};

inline double phase(double x)
{
    // 四阶起落：一、二、三阶端导数同时为零，连续拼接不会凭空产生边界角冲量。
    const double s = std::min(x, 1. - x);
    const double y = s * s * s * s * (35. + s * (-84. + s * (70. - 20. * s)));
    return x < .5 ? y : 1. - y;
}

inline Rates phaseBounds(double from, double to)
{
    const double left = from * (1. - from);
    const double right = to * (1. - to);
    const double low = std::min(left, right);
    const double high = from <= .5 && to >= .5 ? .25 : std::max(left, right);
    const double first = 140 * high * high * high;
    const double second = 420 * high * high * std::sqrt(std::max(0., 1. - 4 * low));
    const double third = 840 * high * std::max(std::abs(1. - 5 * low), std::abs(1. - 5 * high));
    return {first, second, third};
}

struct Track
{
    Rotation start;
    Vector turn;
    double speed;

    static Track between(Rotation a, Rotation b)
    {
        const Vector angle = logTurn(a.inverse() * b);
        return {a, angle, angle.norm()};
    }
    Rotation at(double u) const
    {
        return start * exponential(turn * u);
    }
};

inline Rotation tangent(Rotation before, Rotation point, Rotation after)
{
    const Vector a = logTurn(point.inverse() * before);
    const Vector b = logTurn(point.inverse() * after);
    return (point * exponential((a + b) * -.25)).normalized();
}

struct Squad
{
    Track baseline;
    Track guidance;
    Vector pivot;
    double arm;
    double speed = 0;
    double jerk = 0;
    double duration = 0;
    Index probes = 0;

    bool start(const KpuCameraPlan &plan)
    {
        Rotation q[4];
        for (int i = 0; i < 4; ++i)
        {
            const double *data = plan.wxyz + 4 * i;
            const Rotation raw{data[0], read(data + 1)};
            if (!(std::abs(raw.norm2() - 1.) <= 1.e-5))
            {
                return false;
            }
            q[i] = raw.normalized();
            if (i && std::abs((q[i - 1].inverse() * q[i]).scalar) <= 1.e-9)
            {
                return false;
            }
        }
        baseline = Track::between(q[1], q[2]);
        guidance = Track::between(tangent(q[0], q[1], q[2]), tangent(q[1], q[2], q[3]));
        pivot = read(plan.pivot);
        arm = plan.arm;
        duration = plan.requested;
        return valid(pivot) && arm > .01 && arm <= 100 && duration >= .001 && duration <= 120;
    }

    Rotation sample(double u) const
    {
        const Rotation a = baseline.at(u);
        const Rotation b = guidance.at(u);
        const Vector angle = logTurn(a.inverse() * b);
        return (a * exponential(angle * (2 * u * (1 - u)))).normalized();
    }

    Rates rotationRates(double theta, double velocity, double from, double to) const
    {
        const double a = baseline.speed;
        // C=A⁻¹B，体角速度 v=b−C⁻¹a，因此 |v'|≤|a||v|，|v''|≤|a||v|(|a|+|v|)。
        const Rates local{velocity, a * velocity, a * velocity * (a + velocity)};
        const auto x = local.logarithmic(theta);
        const double u = std::clamp(.5, from, to);
        const double weight = 2. * u * (1. - u);
        const double slope = std::max(std::abs(2 - 4 * from), std::abs(2 - 4 * to));
        const Rates twist{
            slope * theta + weight * x.first,
            4. * theta + 2. * slope * x.first + weight * x.second,
            12. * x.first + 3. * slope * x.second + weight * x.third,
        };
        const auto w = twist.angular();
        // Q=A exp(twist)，Ω=exp(−twist)a+w。这里先界定 Ω 与其前两阶体导数。
        return {a + w.first, a * w.first + w.second, a * (w.first * w.first + w.second) + w.third};
    }

    bool interval(double left, double right)
    {
        const double from = phase(left);
        const double to = phase(right);
        const double u = .5 * (from + to);
        const double half = .5 * (to - from);
        const Rotation relative = baseline.at(u).inverse() * guidance.at(u);
        const double reach = baseline.speed + guidance.speed;
        const double theta = logTurn(relative).norm() + half * reach + 1.e-12;
        if (theta >= std::numbers::pi - 1.e-8)
        {
            return false;
        }
        const Vector v = guidance.turn - relative.inverse().apply(baseline.turn);
        const double estimate = v.norm() + baseline.speed * half * reach;
        const Rates body = rotationRates(theta, std::min(reach, estimate) + 1.e-12, from, to);
        const double chart = logTurn(baseline.start.inverse() * sample(u)).norm() + half * body.first + 1.e-12;
        if (chart >= std::numbers::pi - 1.e-8)
        {
            return false;
        }
        const auto clock = phaseBounds(left, right);
        const Rates world{body.first, body.second, body.third + body.first * body.second};
        const double normalized = std::max(world.compose(clock), body.logarithmic(chart).compose(clock));
        jerk = std::max(jerk, normalized);
        speed = std::max(speed, body.first * clock.first);
        return true;
    }

    bool schedule()
    {
        constexpr int bins = 64;
        for (int i = 0; i < bins; ++i)
        {
            if (!interval(i / double(bins), (i + 1) / double(bins)))
            {
                return false;
            }
        }
        const double seconds = zenith::cinema::duration::minimum(duration, jerk);
        if (!(seconds > 0.))
        {
            return false;
        }
        duration = seconds;
        jerk /= seconds * seconds * seconds;
        speed /= seconds;
        return duration <= 120 && std::isfinite(jerk) && jerk <= 180;
    }

    bool clear(const Tree &scene)
    {
        if (!scene.aboveGround(pivot))
        {
            return false;
        }
        // 每一段的中点光轴扩张到包含整个角锥，臂上任一点相对中点偏移都不超过 L·ωmax·Δt/2。
        constexpr int bins = 128;
        const double margin = arm * speed * duration / (2 * bins) + 1.e-9;
        for (int i = 0; i < bins; ++i)
        {
            const Rotation q = sample(phase((i + .5) / bins));
            const Vector delta = q.apply({0, 0, -arm});
            const auto hit = scene.cast({pivot, delta, lensRadius + margin});
            ++probes;
            if (!scene.aboveGround(pivot + delta) || hit.face != none || !valid(pivot + delta))
            {
                return false;
            }
        }
        return true;
    }

    void image(double seconds, KpuCameraImage &out) const
    {
        const Rotation q = sample(phase(seconds / duration));
        out.wxyz[0] = q.scalar;
        write(out.wxyz + 1, q.axis);
        const Vector forward = q.apply({0, 0, 1});
        write(out.forward, forward);
        write(out.up, q.apply({0, 1, 0}));
        write(out.eye, pivot - forward * arm);
    }
};
} // namespace zenith::cinema
