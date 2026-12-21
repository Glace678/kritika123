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
    void shape(int i, Hull &out) const
    {
        if (i < B)
        {
            V x = q[i].rotate({half, 0, 0}), y = q[i].rotate({0, half, 0}), z = q[i].rotate({0, 0, half});
            out.count = 8;
            for (int k = 0; k < 8; k++)
            {
                const auto offsetX = k & 1 ? x : -x;
                const auto offsetY = k & 2 ? y : -y;
                const auto offsetZ = k & 4 ? z : -z;
                out.xyz[k] = p[i] + offsetX + offsetY + offsetZ;
            }
        }
        else
        {
            auto &shard = block.pieces[i - B];
            out.count = shard.n;
            for (int k = 0; k < out.count; ++k)
            {
                out.xyz[k] = p[i] + q[i].rotate(shard.verts[k]);
            }
        }
    }
    static int slot(int i, int j, int k)
    {
        return ((i * 4051) ^ (j + 1) * 227 ^ (k * 67)) & (cap - 1);
    }
    int root(int i)
    {
        while (i != leader[i])
        {
            leader[i] = leader[leader[i]];
            i = leader[i];
        }
        return i;
    }
    void add(int a, int b, V pos, V n, float depth, int k)
    {
        if (count >= 8192)
        {
            throw "contact capacity";
        }

        V ra = pos - p[a], rb = b >= 0 ? pos - p[b] : V{};
        const auto frame = SurfaceFrame::from(n);
        zenith::physics::Mobility mobility;
        mobility.add(massInv[a], inertia[a], frame.components(ra));
        if (b >= 0)
        {
            int s = root(a), t = root(b);
            if (s != t)
            {
                leader[t] = s;
            }

            mobility.add(massInv[b], inertia[b], frame.components(rb));
            if (sleep[a] != sleep[b])
            {
                sleep[a] = sleep[b] = false;
                quiet[a] = quiet[b] = 0;
            }
        }
        Contact &c = list[count++];
        c = {a, b, k, ra, rb, n, depth, mobility.relaxation(), 0, {}, frame, 0};
        auto &old = cache[slot(a, b, k)];
        if (old.a == a && old.b == b && old.key == k && dot(n, old.n) > .98f)
        {
            c.jn = old.jn * .76;
            c.jt = frame.tangent(old.jt) * .76;
            ++applied;
        }
    }
    void floor(int i)
    {
        if (p.y[i] - rad[i] > -.39f || sleep[i])
        {
            return;
        }

        Hull h;
        shape(i, h);
        int ids[4] = {}, n = 0;
        for (int j = 0; j < h.count; j++)
        {
            if (h.xyz[j].y > -.3898f)
            {
                continue;
            }

            int k = n;
            while (k > 0 && h.xyz[j].y < h.xyz[ids[k - 1]].y)
            {
                if (k < 4)
                {
                    ids[k] = ids[k - 1];
                }
                --k;
            }
            if (k < 4)
            {
                ids[k] = j;
            }

            n = std::min(n + 1, 4);
        }
        manifolds += n == 4;
        for (int j = 0; j < n; j++)
        {
            V contact = h.xyz[ids[j]];
            add(i, -1, contact, {0, 1, 0}, std::max(0.f, -.39f - contact.y), ids[j]);
        }
    }
    using Rotations = std::array<zenith::physics::Rotation, bodies>;
    using Local = std::array<Site, 64>;

    static Site precise(V v)
    {
        return {v.x, v.y, v.z};
    }
    static V narrow(Site v)
    {
        return {float(v.x), float(v.y), float(v.z)};
    }
    zenith::geometry::Travel moving(int i, V old, zenith::physics::Rotation start, Local &out) const
    {
        using namespace zenith::geometry;
        int size = 8;
        if (i < B)
        {
            const auto vertices = boxVertices({half, half, half});
            std::copy(vertices.begin(), vertices.end(), out.begin());
        }
        else
        {
            const auto &piece = block.pieces[i - B];
            size = piece.n;
            for (int j = 0; j < size; ++j)
            {
                out[j] = precise(piece.verts[j]);
            }
        }
        const auto turn = logTurn(orientation[i] * start.inverse());
        const auto shift = precise(p[i]) - precise(old);
        double radius = rad[i];
        for (int j = 0; j < size; ++j)
        {
            radius = std::max(radius, out[j].norm());
        }
        return {{out.data(), static_cast<unsigned>(size)}, precise(old), shift, start, turn, radius};
    }
    void moveTo(int i, const zenith::geometry::Convex &pose)
    {
        p.set(i, narrow(pose.center));
        orientation[i] = pose.attitude;
        q[i] = Q::render(pose.attitude);
    }
    // 两个包围球的相对中心线离得过远时直接排除；其余高速邻近对须考虑两端姿态。
    bool continuous(int a, int b, const XYZ<bodies> &old, const Rotations &previous)
    {
        const V initial = old[a] - old[b];
        const V travel = p[a] - p[b] - initial;
        const float squared = mag2(travel);
        const double speedA = w[a].dot(w[a]) * rad[a] * rad[a];
        const double speedB = w[b].dot(w[b]) * rad[b] * rad[b];
        if (squared < .0025f && (speedA + speedB) * dt * dt < .0025f)
        {
            return false;
        }
        const float t = squared > 0 ? sat(-dot(initial, travel) / squared, 0.f, 1.f) : 0.f;
        const float bound = rad[a] + rad[b] + .00002f;
        if (mag2(initial + travel * t) > bound * bound)
        {
            return false;
        }
        Local x, y;
        const auto left = moving(a, old[a], previous[a], x);
        const auto right = moving(b, old[b], previous[b], y);
        const auto found = zenith::geometry::sweep(left, right, 1.e-6);
        if (found.status == 0)
        {
            return false;
        }
        if (found.status < 0)
        {
            // 无法证明分离时停在已经验证的时刻，并统计未裁决；不允许高速物体穿过后当作成功。
            ++unstable;
            moveTo(a, left.at(found.fraction));
            moveTo(b, right.at(found.fraction));
            return true;
        }
        if (found.fraction == 0 && dot(initial, initial + travel) >= 0)
        {
            // 初始重叠但未跨过对方中心，交给端点流形修正，避免把正在分开的物体锁死。
            return false;
        }
        moveTo(a, left.at(found.fraction));
        moveTo(b, right.at(found.fraction));
        const V axis = found.fraction == 0 ? unit(initial) : unit(narrow(found.normal));
        add(a, b, narrow(found.point), axis, 0, 65);
        return true;
    }
    void collide(int a, int b, const XYZ<bodies> &old, const Rotations &previous)
    {
        if ((sleep[a] && sleep[b]) || continuous(a, b, old, previous))
        {
            return;
        }
        const float radius = rad[a] + rad[b];
        const V ab = p[a] - p[b];
        if (mag2(ab) > radius * radius)
        {
            return;
        }
        if (a < B && b < B)
        {
            // Separating planes on either OBB reject circumsphere false positives cheaply.
            auto apart = [&](V local) {
                float h = half + rad[a];
                return std::max({std::abs(local.x), std::abs(local.y), std::abs(local.z)}) > h;
            };
            if (apart(q[a].conj().rotate(ab)) || apart(q[b].conj().rotate(ab)))
            {
                return;
            }
        }
        Hull x, y;
        shape(a, x);
        shape(b, y);
        float info[4]{};
        ++convex;
        int hit = kp_convex(&x.xyz[0].x, x.count, &y.xyz[0].x, y.count, info);
        if (hit < 0)
        {
            hit = kp_convex(&y.xyz[0].x, y.count, &x.xyz[0].x, x.count, info);
        }

        if (hit < 0)
        {
            ++unstable;
            return;
        }
        if (!hit)
        {
            return;
        }

        ++epa;
        V n{info[0], info[1], info[2]};
        if (dot(n, ab) < 0)
        {
            n = -n;
        }

        V sx = x.support(-n), sy = y.support(n);
        // Select incident vertices in the reference slab. Edge/edge contacts get one point.
        int used = 0;
        for (int j = 0; j < x.count && used < 4; ++j)
        {
            V point = x.xyz[j];
            if (dot(point - sx, n) > .001f)
            {
                continue;
            }

            V candidate = point + n * (info[3] * .5f);
            if (b < B)
            {
                V r = q[b].conj().rotate(candidate - p[b]);
                if (std::max({std::abs(r.x), std::abs(r.y), std::abs(r.z)}) > half + .001f)
                {
                    continue;
                }
            }
            add(a, b, candidate, n, info[3], j);
            ++used;
        }
        if (!used)
        {
            add(a, b, (sx + sy) * .5f, n, info[3], 64);
        }

        manifolds += used == 4;
    }
    void impulse(int a, V arm, Motion d)
    {
        v.set(a, v[a] + d * massInv[a]);
        w.set(a, w[a] + widen(arm).cross(d) * inertia[a]);
    }
    void impulse(const Contact &c, Motion d)
    {
        impulse(c.a, c.arm, d);
        if (c.b >= 0)
        {
            impulse(c.b, c.armB, d * -1);
        }
    }
    // 位置冲量不写 v 或 w。把法向穿透拆到整个接触岛，避免四个接触点反复推同一物体。
    void splitPosition()
    {
        XYZ<bodies> shift{};
        for (int pass = 0; pass < 4; ++pass)
        {
            for (int j = 0; j < count; ++j)
            {
                auto &c = list[j];
                const V other = c.b < 0 ? V{} : shift[c.b];
                const float mass = massInv[c.a] + (c.b < 0 ? 0.f : massInv[c.b]);
                const float gap = dot(c.n, shift[c.a] - other);
                const float target = .65f * std::max(0.f, c.depth - .0003f);
                const float previous = c.pseudo;
                c.pseudo = std::max(0.f, previous + (target - gap) / mass);
                const V displacement = c.n * (c.pseudo - previous);
                shift.set(c.a, shift[c.a] + displacement * massInv[c.a]);
                if (c.b >= 0)
                {
                    shift.set(c.b, shift[c.b] - displacement * massInv[c.b]);
                }
            }
        }
        for (int i = 0; i < active; ++i)
        {
            p.set(i, p[i] + shift[i]);
        }
    }
    void relax(const bool *islands)
    {
        for (int pass = 0; pass < 8; ++pass)
        {
            for (int j = 0; j < count; ++j)
            {
                auto &c = list[j];
                if (islands && !islands[root(c.a)])
                {
                    continue;
                }
                Motion dv = v[c.a] + w[c.a].cross(widen(c.arm));
                if (c.b >= 0)
                {
                    dv = dv - (v[c.b] + w[c.b].cross(widen(c.armB)));
                }
                impulse(c, c.frame.update(dv, c.mass, c.jn, c.jt));
            }
        }
    }
    // 速度 velocity [m/s]，角速度 spin [rad/s]，动能 kinetic energy [J]。
    double energy(int i, Motion velocity, Motion spin) const
    {
        return .5 * (velocity.dot(velocity) / massInv[i] + spin.dot(spin) / inertia[i]);
    }
    // 岛内求和按岛分组；对外的总动能按刚体序号求和。两种顺序必须分别非增。
    // 只有岛内局部回滚可能改变总和时，才额外重新遍历向外报告的状态。
    double orderedEnergy() const
    {
        double result = 0;
        for (int i = 0; i < active; ++i)
        {
            result += energy(i, v[i], w[i]);
        }
        return result;
    }
    bool restoreGains(const Rates<bodies> &start, const Rates<bodies> &spin, bool *rejected)
    {
        double before[bodies]{}, after[bodies]{};
        double totalIn = 0, totalOut = 0;
        for (int i = 0; i < active; ++i)
        {
            const int group = root(i);
            const double entry = energy(i, start[i], spin[i]);
            const double trial = energy(i, v[i], w[i]);
            before[group] += entry;
            after[group] += trial;
            totalIn += entry;
            totalOut += trial;
            if (!std::isfinite(after[group]))
            {
                throw "invalid contact velocity";
            }
        }
        bool changed = false;
        for (int i = 0; i < active; ++i)
        {
            const int group = root(i);
            rejected[group] = after[group] > before[group];
            if (rejected[group])
            {
                v.set(i, start[i]);
                w.set(i, spin[i]);
                changed = true;
            }
        }
        if (changed)
        {
            totalOut = orderedEnergy();
        }
        // 极端舍入导致按序总和上涨时，撤销本次接触速度事务并清掉参与岛的热缓存。
        if (totalOut > totalIn)
        {
            ++orderRollbacks;
            v = start;
            w = spin;
            for (int j = 0; j < count; ++j)
            {
                rejected[root(list[j].a)] = true;
            }
            changed = true;
        }
        if (changed)
        {
            for (int j = 0; j < count; ++j)
            {
                auto &c = list[j];
                if (rejected[root(c.a)])
                {
                    c.jn = 0;
                    c.jt = {};
                }
            }
        }
        return changed;
    }
    void solve()
    {
        if (count > 0)
        {
            splitPosition();
            const auto start = v;
            const auto spin = w;
            for (int j = 0; j < count; j++)
            {
                const auto &c = list[j];
                impulse(c, c.frame.normal * c.jn + c.jt);
            }
            relax(nullptr);
            bool rejected[bodies]{};
            if (restoreGains(start, spin, rejected))
            {
                relax(rejected);
                restoreGains(start, spin, rejected);
            }
        }
        hits += count;
        for (int j = 0; j < count; j++)
        {
            auto &c = list[j];
            cache[slot(c.a, c.b, c.key)] = {c.a, c.b, c.key, c.jn, c.jt, c.n};
        }
        bool moving[bodies]{};
        for (int i = 0; i < active; ++i)
        {
            if (v[i].dot(v[i]) + .01f * w[i].dot(w[i]) > .0016f || p.y[i] > -.08f)
            {
                quiet[i] = 0;
            }

            else
            {
                quiet[i] = std::min(90, quiet[i] + 1);
            }

            moving[root(i)] |= quiet[i] < 90;
        }
        awake = 0;
        for (int i = 0; i < active; ++i)
        {
            sleep[i] = !moving[root(i)];
            if (sleep[i])
            {
                v.set(i, {});
                w.set(i, {});
                ++asleep;
            }
            else
            {
                ++awake;
            }
        }
    }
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
            floor(i);
            scanGrid(grid, i, old, previous);
        }
        solve();
    }
};
} // namespace ultra
