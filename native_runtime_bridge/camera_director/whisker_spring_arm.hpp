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
        const bool fast = error > 0 || velocity < 0 || (error == 0 && velocity > 0);
        const double omega = fast ? 42. : 5.5;
        const double slope = velocity + omega * error;
        if (fast && velocity < 0 && slope < 0)
        {
            // 向内动量越过目标后仍以 42 rad/s 制动，在精确零速时刻切换至 5.5 rad/s 慢放。
            const double stop = velocity / (omega * slope);
            if (stop > 0 && stop < seconds)
            {
                const Arm halted{target + (slope / omega) * std::exp(-omega * stop), 0.};
                return halted.advance(target, seconds - stop, 5.5);
            }
        }
        else if (!fast && slope > 0 && error < 0)
        {
            // 向外慢放如跨越目标，精确在零误差时交由 42 rad/s 抑制过冲；重用交点速度。
            const double split = -error / slope;
            if (split > 0 && split < seconds)
            {
                const Arm crossing{target, slope * std::exp(-omega * split)};
                return crossing.advance(target, seconds - split, 42.);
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
    const bool time = input.seconds >= 1.e-6 && input.seconds <= .25 && std::abs(input.air_height) <= 1.e5;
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
    return arm && valid(read(state.eye)) && state.fit >= 0 && state.fit <= 1000
        && std::abs(state.yaw) <= 1.e6
        && std::abs(state.pitch) <= 1.5 && std::abs(state.slide) <= 50;
}

struct Navigator
{
    const Tree &tree;
    const Framing layout;
    KpuCameraFrame &out;
    bool boundedGround;

  private:
    bool groundAdmissible(Vector point) const
    {
        return tree.aboveGround(point) && (!boundedGround || tree.groundSupports(point, lensRadius));
    }

    double sweepClearance(Vector origin, View view, double requested, double radius,
                          bool checkGround, bool &clamped) const
    {
        const Vector delta = view.forward * -requested;
        const Hit hit = probe(origin, delta, radius);
        const double edge = checkGround ? tree.groundTravel(origin, delta, radius) : 1.;
        clamped = hit.face != none || edge != 1.;
        if (!clamped)
        {
            return requested;
        }
        return std::min(edge, hit.t) * requested - .003;
    }

  public:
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
                // 机位位于 pivot - forward * length，增大 yaw 使机位沿 -right 移动，
                // 取负号可按右手定则将机位沿墙面外法线推离侧墙。
                integral -= strength * view.forward.cross(hit.normal).y;
            }
        }
        return 8. * integral / 16.;
    }

    double limit(View view, double length) const
    {
        bool clamped = false;
        const double clearance = sweepClearance(layout.pivot, view, length, lensRadius, boundedGround, clamped);
        if (clamped)
        {
            out.flags |= 1;
        }
        return clearance;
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
        if (radial.face != none || !valid(eye) || !tree.aboveGround(eye)
            || (boundedGround && !tree.groundSupports(eye, lensRadius)))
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

    double transition(const KpuCameraPose &from, double yaw, double pitch) const
    {
        // 细柱两侧可能都很开阔，但中间弧线先变窄再变宽。视角调整不能只看终点臂长。
        double target = out.limit;
        for (int i = 0; i < 8; ++i)
        {
            const double s = i / 8.;
            const double a = from.yaw + s * (yaw - from.yaw);
            const double b = from.pitch + s * (pitch - from.pitch);
            const auto radial = limit(View::from(a, b), out.desired);
            target = std::min(target, radial);
        }
        const double coast = std::max(0., from.velocity) / 42.;
        return std::max(.002, target - coast - .003);
    }

    // 对已逼近墙面的移动锚点，反求临界阻尼本帧能停在安全长度的目标。
    // L(dt)=L0+v0*dt*exp(-x)+(1-(1+x)*exp(-x))*(target-L0)，x=42*dt。
    // 反解只作提案。越过切换面仍由分段积分器给出实际末速，最终沿用两次球扫。
    bool brake(const KpuCameraPose &from, double yaw, double pitch, double dt, KpuCameraPose &next) const
    {
        const double cap = std::min(from.length, out.limit);
        const double x = 42. * dt;
        const double decay = std::exp(-x);
        double gain = 1. - (1. + x) * decay;
        if (x < .001)
        {
            gain = x * x * (.5 - x * (1. / 3 - x * (1. / 8 - x * (1. / 30 - x / 144.))));
        }
        if (!(gain > 0.) || cap < .002)
        {
            return false;
        }
        const double gap = from.length - cap + from.velocity * dt * decay;
        const double target = std::clamp(from.length - gap / gain, .002, cap);
        const Arm before{from.length, from.velocity};
        const Arm proposed = before.integrate(target, dt);
        if (!turn(from, yaw, pitch, proposed, next))
        {
            return false;
        }
        out.flags |= 64;
        out.limit = target;
        return true;
    }

    double lookAhead(Vector anchor, View view, double requested, double reserveRadius) const
    {
        if (!tree.groundSupports(anchor, lensRadius) || !tree.aboveGround(anchor))
        {
            return .002;
        }
        bool clamped = false;
        const double clearance = sweepClearance(anchor, view, requested, reserveRadius, true, clamped);
        return clamped ? std::max(.002, clearance) : clearance;
    }

    double reserved(const KpuCameraPose &from, double yaw, double pitch, double dt) const
    {
        const View previous = View::from(from.yaw, from.pitch);
        const View planned = View::from(yaw, pitch);
        const Vector oldAnchor = read(from.eye) + previous.forward * from.length;
        const Vector motion = layout.pivot - oldAnchor;
        const double speedSquared = motion.dot(motion) / (dt * dt);
        if (!(speedSquared >= 1.e-12 && speedSquared <= 144.))
        {
            return out.limit;
        }
        // 单向速度来自已接收两帧；沿当前切向提前量覆盖臂长约三个惯性时间窗。
        const Vector velocity = motion * (1. / dt);
        const double along = velocity.dot(planned.forward);
        const double tangentialSquared = std::max(0., speedSquared - along * along);
        const double tangential = std::min(1., tangentialSquared / speedSquared);
        const double horizon = (2. + 4. * tangential) / 42.;
        // 预测半径仅按切向运动增加最多 3 cm；纵向不会因预探半径扩大而过度急停。
        const double reserveRadius = lensRadius + .03 * tangential;
        const double length = out.desired;
        double result = out.limit;
        for (int index = 1; index <= 4; ++index)
        {
            const Vector probeOrigin = layout.pivot + velocity * (horizon * index / 4.);
            const double future = lookAhead(probeOrigin, planned, length, reserveRadius);
            result = std::min(result, future);
        }
        return result;
    }

    bool position(const KpuCameraPose &from, double yaw, double pitch, double dt, KpuCameraPose &next) const
    {
        if (!from.live)
        {
            return feasible(from, yaw, pitch, {out.limit, 0.}, next);
        }
        const double target = boundedGround ? reserved(from, yaw, pitch, dt) : out.limit;
        const Arm before{from.length, from.velocity};
        Arm arm = before.integrate(target, dt);
        if (feasible(from, yaw, pitch, arm, next))
        {
            out.limit = target;
            return true;
        }
        out.limit = transition(from, yaw, pitch);
        arm = before.integrate(out.limit, dt);
        if (turn(from, yaw, pitch, arm, next))
        {
            return true;
        }
        if (brake(from, yaw, pitch, dt, next))
        {
            return true;
        }
        // 权威闭域只发布连续可达解；调用者在突变时可明确重置，不暗中清零臂长速度。
        if (boundedGround)
        {
            return false;
        }
        // 发生突然传送或环境突变时，优先守住两个连续区间；明确标记硬保护，不计入平滑通过。
        out.flags |= 4;
        return turn(from, yaw, pitch, {std::min(from.length, out.limit), 0.}, next);
    }

    int step(const KpuCameraControl &input, const KpuCameraPose &from, KpuCameraPose &next) const
    {
        // 两端在闭合凸矩形域的半径内缩范围，即能保证其间的镜头球不越过网格边界。
        if (!groundAdmissible(layout.pivot) || (from.live && !groundAdmissible(read(from.eye))))
        {
            return -4;
        }
        constexpr double tau = 2 * std::numbers::pi;
        const double dt = input.seconds;
        const double baseYaw = from.live ? from.yaw : input.yaw;
        const double basePitch = from.live ? from.pitch : layout.pitch;
        const View initial = View::from(baseYaw, basePitch);
        const double goal = layout.length(input, initial, from);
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
        next.fit = layout.fit(input, planned);
        out.desired = layout.length(input, planned, from);
        out.limit = limit(planned, out.desired);
        if (out.limit < .002)
        {
            return -2;
        }
        if (!position(from, yaw, pitch, dt, next))
        {
            return -3;
        }
        next.yaw = std::remainder(next.yaw, tau);
        layout.publish(next, out);
        return 1;
    }
};
} // namespace zenith::cinema
