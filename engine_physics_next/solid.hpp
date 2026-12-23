// 【模块职责】求解三维场景物体接触、破碎物落水与刚体睡眠岛。
// 【上游入口与下游输出】Room::advance 调用 step，真实冲量更新速度，位置投影仅修正穿透。
// 【线程模型与不变量】单写，无步内堆分配；一个接触岛不能靠热启动增加机械动能。
// 【安全修改指南（供人类与轻量 AI 阅读）】更改接触参数后运行 make ultra 与 tools/zenith_physics_tests/verify.py。
#pragma once
#include "fracture.hpp"
#include "surface_frame.hpp"
#include "../zenith/physics/sweep.hpp"
namespace ultra
{
constexpr int bodies = B + F;
struct Solid
{
    struct Hull
    {
        V xyz[64];
        int count;
        V support(V dir) const
        {
            V q = xyz[0];
            for (int i = 1; i < count; i++)
            {
                if (dot(xyz[i], dir) > dot(q, dir))
                {
                    q = xyz[i];
                }
            }

            return q;
        }
    };
    struct Contact
    {
        int a, b, key;
        V arm, armB, n;
        float depth;
        double mass, jn;
        Motion jt;
        SurfaceFrame frame;
        float pseudo;
    };
    struct Cached
    {
        int a = -2, b = -2, key = 0;
        double jn = 0;
        Motion jt{};
        V n{};
    };
    XYZ<bodies> p;
    Rates<bodies> v, w;
    Q q[bodies]{};
    zenith::physics::Rotation orientation[bodies]{};
    alignas(64) float massInv[bodies]{}, inertia[bodies]{}, rad[bodies]{}, rho[bodies]{};
    int quiet[bodies]{}, leader[bodies]{};
    bool sleep[bodies]{};
    static constexpr int cap = 16384;
    Cached cache[cap]{};
    Contact list[8192];
    int count = 0, awake = 0, active = B;
    Fracture block;
    uint64_t hits = 0, convex = 0, epa = 0, unstable = 0, wasWet = 0, applied = 0, manifolds = 0,
             asleep = 0;
    uint64_t orderRollbacks = 0;
    static constexpr float half = .071f;
    explicit Solid(Random &r)
    {
        for (int i = 0; i < B; ++i)
        {
            int x = i % 32, z = i / 32;
            float a = .24f + x * .393f, b = .24f + z * .393f;
            if (std::abs(a - 6.4f) < 1.1f && std::abs(b - 6.4f) < 1.1f)
            {
                a -= .135f;
            }

            p.set(i, {a, .31f + .2f * r.next(), b});
            v.set(i, {.11f * r.both(), -.45f * r.next(), .11f * r.both()});
            w.set(i, {r.both() * 5, r.both() * 6, r.both() * 7});
            rho[i] = i % 3 ? .73f : 1.64f;
            rad[i] = half * 1.73206f;
            massInv[i] = 1;
            inertia[i] = 1.5f / (half * half);
        }
    }
    void impact(V pos, V change, Random &r)
    {
        impact(pos, change, r, FractureBox{});
    }

    void impact(V pos, V change, Random &r, const FractureBox &bounds)
    {
        if (block.broken || mag2(change) < 25.f)
        {
            return;
        }

        block.split(r, bounds);
        active = bodies;
        for (int i = B; i < bodies; i++)
        {
            auto &shard = block.pieces[i - B];
            V outward = shard.rest;
            p.set(i, pos + outward * 1.011f);
            v.set(i, widen(unit(outward) * 2.5f + change * .3f));
            w.set(i, {r.both() * 6, r.both() * 5, r.both() * 4});
            rho[i] = i % 2 ? .54f : 2.05f;
            rad[i] = shard.bound;
            massInv[i] = .003f / (rho[i] * shard.volume);
            inertia[i] = 2.5f * massInv[i] / (rad[i] * rad[i]);
        }
    }
    void shape(int i, Hull &out) const;
    static int slot(int i, int j, int k);
    int root(int i);
    void add(int a, int b, V pos, V n, float depth, int k);
    void floor(int i);
    using Rotations = std::array<zenith::physics::Rotation, bodies>;
    using Local = std::array<Site, 64>;

    static Site precise(V v);
    static V narrow(Site v);
    zenith::geometry::Travel moving(int i, V old, zenith::physics::Rotation start, Local &out) const;
    void moveTo(int i, const zenith::geometry::Convex &pose);
    // 两个包围球的相对中心线离得过远时直接排除；其余高速邻近对须考虑两端姿态。
    bool continuous(int a, int b, const XYZ<bodies> &old, const Rotations &previous);
    void collide(int a, int b, const XYZ<bodies> &old, const Rotations &previous);
    void impulse(int a, V arm, Motion d);
    void impulse(const Contact &c, Motion d);
    // 位置冲量不写 v 或 w。把法向穿透拆到整个接触岛，避免四个接触点反复推同一物体。
    void splitPosition();
    void relax(const bool *islands);
    // 速度 velocity [m/s]，角速度 spin [rad/s]，动能 kinetic energy [J]。
    double energy(int i, Motion velocity, Motion spin) const;
    // 岛内求和按岛分组；对外的总动能按刚体序号求和。两种顺序必须分别非增。
    // 只有岛内局部回滚可能改变总和时，才额外重新遍历向外报告的状态。
    double orderedEnergy() const;
    bool restoreGains(const Rates<bodies> &start, const Rates<bodies> &spin, bool *rejected);
    void solve();
    struct Grid
    {
        int head[32 * 32];
        int next[bodies];
        float maxExtent = 0;
        Grid()
        {
            std::fill_n(head, 1024, -1);
        }
    };
    // 将运动段中点登记在网格中，用扫掠球的半径决定搜索跨度；不能仅比较最终位置。
    void scanGrid(Grid &grid, int i, const XYZ<bodies> &old, const Rotations &previous)
    {
        const V mid = (p[i] + old[i]) * .5f;
        const int x = int(mid.x * 2.5f);
        const int z = int(mid.z * 2.5f);
        if (x < 0 || z < 0 || x > 31 || z > 31)
        {
            throw "invalid location";
        }
        const float extent = rad[i] + len(p[i] - old[i]) * .5f + .00001f;
        const int span = std::min(31, int((extent + grid.maxExtent) * 2.5f) + 1);
        grid.maxExtent = std::max(grid.maxExtent, extent);
        for (int y = std::max(0, z - span); y <= std::min(31, z + span); ++y)
        {
            for (int h = std::max(0, x - span); h <= std::min(31, x + span); ++h)
            {
                for (int j = grid.head[h + 32 * y]; j != -1; j = grid.next[j])
                {
                    collide(i, j, old, previous);
                }
            }
        }
        grid.next[i] = grid.head[x + 32 * z];
        grid.head[x + 32 * z] = i;
    }
    void advanceBody(Water &water, int i)
    {
        V a = p[i];
        Motion vel = v[i], omega = w[i];
        int k = Water::cell(a);
        float surface = water.h[k];
        float depth = i < B ? half : rad[i] * .6f;
        float immersion =
            water.bed[k] > 0 ? sat(.5f + (surface - a.y) * (.5f / depth), 0.f, 1.f) : 0;
        vel.y -= g * dt;
        if (immersion > 0)
        {
            ++wasWet;
            float force = g * immersion / rho[i];
            const Motion current{water.u[k], 0, water.v[k]};
            const Motion relative = vel - current * (.8f / std::max(.03f, water.bed[k]));
            const Motion drag = relative * (-immersion * relative.norm() * 2.1f);
            vel = vel + capSpeed(drag + Motion{0, force, 0}, 50.f) * dt;
            V normal =
                unit({water.h[k - 1] - water.h[k + 1], 2 * dx, water.h[k - N] - water.h[k + N]});
            const Motion torque = widen(cross(q[i].rotate({0, 1, 0}), normal));
            omega = omega + torque * (force * dt * 2.1f * (1 - immersion));
            omega = omega * (1 - .04f * immersion);
            if (immersion < 1 && std::abs(relative.y) > .035f)
            {
                water.displace(k, float(-relative.y * std::min(.035f, depth * .056f)));
            }
        }
        vel = capSpeed(vel, 25);
        a += renderValue(vel * dt);
        omega = capSpeed(omega, 33);
        if (a.x < .18f || a.x > 12.5f)
        {
            a.x = sat(a.x, .18f, 12.5f);
            vel.x *= -.6f;
        }
        if (a.z < .18f || a.z > 12.5f)
        {
            a.z = sat(a.z, .18f, 12.5f);
            vel.z *= -.6f;
        }
        const zenith::physics::Vector rate{omega.x, omega.y, omega.z};
        orientation[i] = zenith::physics::advanceIsotropic(orientation[i], rate, dt);
        q[i] = Q::render(orientation[i]);
        p.set(i, a);
        v.set(i, vel);
        w.set(i, omega);
    }
    void step(Water &water, Random &r, uint32_t tick, bool legacyScene = true)
    {
        if (legacyScene && tick == 18)
        {
            impact({6.4f, 1.65f, 6.4f}, {2, -7, 0}, r);
        }

        count = 0;
        Grid grid;
        const XYZ<bodies> old = p;
        Rotations previous;
        std::copy_n(orientation, active, previous.begin());
        for (int i = 0; i < active; ++i)
        {
            leader[i] = i;
            if (tick % 19 == 0 && i == int((tick / 19) % B))
            {
                sleep[i] = false;
                v.y[i] = 2.25f;
                w.x[i] += 2.6f;
            }
            if (!sleep[i])
            {
                advanceBody(water, i);
            }
            floor(i);
            scanGrid(grid, i, old, previous);
        }
        solve();
    }
};
} // namespace ultra

#include "solid_contacts.hpp"
#include "solid_solver.hpp"
