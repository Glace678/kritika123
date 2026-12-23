// 【模块职责】刚体形状、连续碰撞、地面和接触流形。
// 【上游入口与下游输出】Solid::step 的宽相与静态地面调用；只追加原有接触。
// 【线程模型与不变量】单线程持有房间；保留原标量执行顺序，不在子步分配。
// 【安全修改指南】运行正常 ultra / ultra_check；对照固定两房轨迹、计数和零分配。
#pragma once
#include "solid.hpp"

namespace ultra
{
inline void Solid::shape(int i, Hull &out) const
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

inline int Solid::slot(int i, int j, int k)
{
    return ((i * 4051) ^ (j + 1) * 227 ^ (k * 67)) & (cap - 1);
}

inline int Solid::root(int i)
{
    while (i != leader[i])
    {
        leader[i] = leader[leader[i]];
        i = leader[i];
    }
    return i;
}

inline void Solid::add(int a, int b, V pos, V n, float depth, int k)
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

inline void Solid::floor(int i)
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

inline Site Solid::precise(V v)
{
    return {v.x, v.y, v.z};
}

inline V Solid::narrow(Site v)
{
    return {float(v.x), float(v.y), float(v.z)};
}

inline zenith::geometry::Travel Solid::moving(int i, V old, zenith::physics::Rotation start, Local &out) const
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

inline void Solid::moveTo(int i, const zenith::geometry::Convex &pose)
{
    p.set(i, narrow(pose.center));
    orientation[i] = pose.attitude;
    q[i] = Q::render(pose.attitude);
}

// 两个包围球的相对中心线离得过远时直接排除；其余高速邻近对须考虑两端姿态。
inline bool Solid::continuous(int a, int b, const XYZ<bodies> &old, const Rotations &previous)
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

inline void Solid::collide(int a, int b, const XYZ<bodies> &old, const Rotations &previous)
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

} // namespace ultra
