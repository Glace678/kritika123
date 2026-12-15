// 【模块职责】实现 16 束球面黄金螺旋前瞻、沿墙导引、镜头球双重扫掠和快收慢放二阶臂长。
// 【上游入口与下游输出】kpu_camera_step 驱动同一视口的姿态，发布投影、淡出和硬约束触发标志。
// 【线程模型与不变量】主路径按闭式 ODE 连续更新。必须同时验证锚点到镜头与上一镜位到当前镜位。
// 【安全修改指南（供人类与轻量 AI 阅读）】硬安全限制与连续弹簧曲线分开统计；无可行过渡时不写回危险镜位。
#pragma once
#include "dual_focus_framing.hpp"

namespace zenith::cinema
{
struct Arm
{
    double length;
    double velocity;

    Arm advance(double target, double seconds, double frequency) const
    {
        const double error = length - target;
        const double slope = velocity + frequency * error;
        const double decay = std::exp(-frequency * seconds);
        return {target + (error + slope * seconds) * decay,
                (velocity - frequency * slope * seconds) * decay};
    }

    Arm integrate(double target, double seconds) const
    {
        const double error = length - target;
        const bool inward = error > 0 || (error == 0 && velocity > 0);
        const double omega = inward ? 42. : 5.5;
        const double slope = velocity + omega * error;
        // 本帧如跨越目标，精确在零误差时分段；重用交点速度而非重置为零。
        if (slope * error < 0)
        {
            const double split = -error / slope;
            if (split < seconds)
            {
                const Arm crossing{target, slope * std::exp(-omega * split)};
                return crossing.advance(target, seconds - split, inward ? 5.5 : 42.);
            }
        }
        return advance(target, seconds, omega);
    }
};

inline bool admissible(const KpuCameraControl &input, const KpuCameraPose &state)
{
    const bool limits = input.minimum > .01 && input.minimum <= input.length && input.length <= input.maximum;
    const bool angles = std::abs(input.yaw) <= 1.e6 && std::abs(input.pitch) <= 1.5;
    const bool focus = input.focus == 0 || (input.focus >= .22 && input.focus <= .38);
    const bool projection = input.fov_x >= .35 && input.fov_x <= 2.5 && input.aspect >= .25 && input.aspect <= 5;
    const bool time = input.seconds > 0 && input.seconds <= .25 && std::abs(input.air_height) <= 1.e5;
    if (!limits || !angles || !focus || !projection || !time || !(input.maximum <= 1000))
    {
        return false;
    }
    if (!valid(read(input.first)) || !valid(read(input.second)) || state.live > 1)
    {
        return false;
    }
    if (!state.live)
    {
        return true;
    }
    const bool arm = state.length > .001 && state.length <= 1.e4 && std::abs(state.velocity) <= 1.e6;
    return arm && valid(read(state.eye)) && std::abs(state.yaw) <= 1.e6
        && std::abs(state.pitch) <= 1.5 && std::abs(state.slide) <= 50;
}

struct Navigator
{
    const Tree &tree;
    const Framing layout;
    KpuCameraFrame &out;

    Hit probe(Vector start, Vector delta, double radius) const
    {
        const Hit hit = tree.cast({start, delta, radius});
        out.casts++;
        out.tests += hit.tests;
        return hit;
    }

    double steer(View view, double length) const
    {
        constexpr double golden = 2.39996322972865332;
        const double width = 1. - std::cos(24 * radians);
        double integral = 0;
        for (int i = 0; i < 16; ++i)
        {
            const double z = 1. - (i + .5) * width / 16.;
            const double r = std::sqrt(1. - z * z);
            const Vector side = view.right * std::cos(i * golden) + view.up * std::sin(i * golden);
            const Vector direction = side * r - view.forward * z;
            const auto hit = probe(layout.pivot, direction * length, 0.);
            out.whiskers[i] = length * hit.t;
            if (hit.face != none && std::abs(view.forward.dot(hit.normal)) < .72)
            {
                const double strength = (1. - hit.t) * (1. - hit.t);
                integral += strength * view.forward.cross(hit.normal).y;
            }
        }
        return 8. * integral / 16.;
    }

    double limit(View view, double length) const
    {
        const Hit hit = probe(layout.pivot, view.forward * -length, lensRadius);
        if (hit.face == none)
        {
            return length;
        }
        out.flags |= 1;
        return hit.t * length - .003;
    }

    bool feasible(const KpuCameraPose &from, double yaw, double pitch, Arm arm, KpuCameraPose &next) const
    {
        if (arm.length < .002 || arm.length > 1.e4 || !(std::abs(arm.velocity) <= 1.e6))
        {
            return false;
        }
        const Vector direction = View::from(yaw, pitch).forward;
        const Vector delta = direction * -arm.length;
        const Vector eye = layout.pivot + delta;
        const auto radial = probe(layout.pivot, delta, lensRadius);
        if (radial.face != none || !valid(eye))
        {
            return false;
        }
        if (from.live)
        {
            const Vector old = read(from.eye);
            if (probe(old, eye - old, lensRadius).face != none)
            {
                return false;
            }
        }
        next.yaw = yaw;
        next.pitch = pitch;
        next.length = arm.length;
        next.velocity = arm.velocity;
        next.live = 1;
        write(next.eye, eye);
        return true;
    }

    bool turn(const KpuCameraPose &from, double yaw, double pitch, Arm arm, KpuCameraPose &next) const
    {
        if (feasible(from, yaw, pitch, arm, next))
        {
            return true;
        }
        if (!from.live || !feasible(from, from.yaw, from.pitch, arm, next))
        {
            return false;
        }
        // 先保住连续臂长，沿球面限制本帧转角；不把包围盒的首次触碰当成实三角相交。
        out.flags |= 32;
        double low = 0;
        double high = 1;
        for (int i = 0; i < 16; ++i)
        {
            const double t = (low + high) * .5;
            const double a = from.yaw + t * (yaw - from.yaw);
            const double b = from.pitch + t * (pitch - from.pitch);
            if (feasible(from, a, b, arm, next))
            {
                low = t;
            }
            else
            {
                high = t;
            }
        }
        return true;
    }

    int step(const KpuCameraControl &input, const KpuCameraPose &from, KpuCameraPose &next) const
    {
        constexpr double tau = 2 * std::numbers::pi;
        const double dt = input.seconds;
        const double baseYaw = from.live ? from.yaw : input.yaw;
        const double basePitch = from.live ? from.pitch : layout.pitch;
        const View initial = View::from(baseYaw, basePitch);
        const double goal = layout.length(input, initial);
        out.avoidance = steer(initial, goal);
        const double oldSlide = from.live ? from.slide : 0.;
        next.slide = out.avoidance + (oldSlide - out.avoidance) * std::exp(-20 * dt);
        if (std::abs(next.slide) > 1.e-9)
        {
            out.flags |= 2;
        }
        const double delta = std::remainder(input.yaw - baseYaw, tau) + next.slide * dt;
        const double yaw = baseYaw + std::clamp(delta, -7. * dt, 7. * dt);
        const double pitch = basePitch + std::clamp(layout.pitch - basePitch, -3. * dt, 3. * dt);
        const auto planned = View::from(yaw, pitch);
        out.desired = layout.length(input, planned);
        out.limit = limit(planned, out.desired);
        if (out.limit < .002)
        {
            return -2;
        }
        Arm arm{out.limit, 0};
        if (from.live)
        {
            const Arm before{from.length, from.velocity};
            arm = before.integrate(out.limit, dt);
        }
        if (!turn(from, yaw, pitch, arm, next))
        {
            out.flags |= 4;
            if (!feasible(from, yaw, pitch, {out.limit, 0}, next))
            {
                return -3;
            }
        }
        next.yaw = std::remainder(next.yaw, tau);
        layout.publish(next, out);
        return 1;
    }
};
} // namespace zenith::cinema
