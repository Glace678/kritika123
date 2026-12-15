// 【模块职责】维护刚流耦合的步长、刚体方向及水体和粒子的状态。
// 【上游入口与下游输出】本地房间步进驱动，供物体浸润、关节姿态及快照读出。
// 【线程模型与不变量】固定步长、每房间一份随机状态，角速度采用世界坐标。
// 【安全修改指南（供人类与轻量 AI 阅读）】调整步长后检查稳定范围并运行 tools/zenith_physics_tests/verify.py。
#pragma once
#include "rigid.hpp"
#include "../zenith/physics/rotation.hpp"
#include "../zenith/physics/shallow_water.hpp"
#include <array>
#include <cstdint>
#include <cstdio>
#include <numbers>
namespace ultra
{
constexpr int N = 256, S = N * N, B = 1000, D = 8000, C = 1024, H = 48, L = 9, R = 4, J = 12, F = 20;
constexpr float dt = body::step, dx = .05f, g = 9.81f, pi = std::numbers::pi_v<float>;
template <class T> constexpr T sat(T x, T lo, T hi)
{
    return std::clamp(x, lo, hi);
}
inline float len(V v)
{
    return std::sqrt(mag2(v));
}
inline V limited(V v, float limit)
{
    return mag2(v) > limit * limit ? unit(v) * limit : v;
}
struct Random
{
    uint32_t state;
    float next()
    {
        state = state * 1664525u + 1013904223u;
        return float(state >> 8) / 16777216.f;
    }
    float both()
    {
        return 2.f * next() - 1;
    }
};
struct Q
{
    float s = 1;
    V a{};
    Q conj() const
    {
        return {s, -a};
    }
    Q normal() const
    {
        float inv = 1.f / std::sqrt(std::max(1e-20f, s * s + mag2(a)));
        return {s * inv, a * inv};
    }
    Q operator*(Q b) const
    {
        return {s * b.s - dot(a, b.a), b.a * s + a * b.s + cross(a, b.a)};
    }
    V rotate(V x) const
    {
        return x + cross(a, x * s + cross(a, x)) * 2.f;
    }
    static Q render(zenith::physics::Rotation rotation)
    {
        const auto vector = rotation.axis;
        return {float(rotation.scalar), {float(vector.x), float(vector.y), float(vector.z)}};
    }
    Q advance(V omega, float delta = dt) const
    {
        const zenith::physics::Rotation current{s, {a.x, a.y, a.z}};
        return render(zenith::physics::advanceIsotropic(current.normalized(), {omega.x, omega.y, omega.z}, delta));
    }
    static Q axis(V a, float radians)
    {
        return {std::cos(.5f * radians), a * std::sin(.5f * radians)};
    }
    Q cap(float limit) const
    {
        Q q = s < 0 ? Q{-s, -a} : *this;
        return q.s < std::cos(.5f * limit) ? axis(unit(q.a), limit) : q;
    }
    Q constrained(float cone, float twist) const
    {
        Q t{s, {0, a.y, 0}};
        t = s * s + a.y * a.y > 1e-10f ? t.normal() : Q{};
        return ((*this * t.conj()).cap(cone) * t.cap(twist)).normal();
    }
};
template <int M> struct alignas(64) XYZ
{
    alignas(64) float x[M]{}, y[M]{}, z[M]{};
    V operator[](int i) const
    {
        return {x[i], y[i], z[i]};
    }
    void set(int i, V v)
    {
        x[i] = v.x;
        y[i] = v.y;
        z[i] = v.z;
    }
};
struct Water
{
    // 求解保留二进制双精度。h 是显示用水面高度，bed 是当前润湿深度，u/v 为单元中心通量。
    alignas(64) KpuWaterCell conserved[S]{};
    alignas(64) float h[S]{}, u[S]{}, v[S]{}, bed[S]{}, foam[S]{};
    XYZ<D> p, w;
    uint64_t landings = 0, emitted = 0, wet = 0, sprayed = 0;
    int next = 0;
    static int cell(V a)
    {
        return sat(int(a.x / dx), 1, N - 2) + N * sat(int(a.z / dx), 1, N - 2);
    }
    static V at(int k)
    {
        return {dx * (k % N), 0, dx * (k / N)};
    }
    void rain(int i, Random &r)
    {
        p.set(i, {.08f + 12.5f * r.next(), 1.f + 1.8f * r.next(), .08f + 12.5f * r.next()});
        w.set(i, {.45f * r.both(), -.4f - r.next(), .45f * r.both()});
    }
    explicit Water(Random &r)
    {
        for (int k = 0; k < S; ++k)
        {
            int x = k % N, z = k / N, edge = std::min({x, z, N - 1 - x, N - 1 - z});
            // 干岸与堤顶高于静水，允许当真实波高超过堤顶时漫过。
            float depth = sat((edge - 2) * .024f, 0.f, .39f);
            if (x >= 172 && x < 179 && z > 78 && z < 128)
            {
                depth = 0;
            }

            bed[k] = depth;
            conserved[k] = {depth, 0, 0, depth > 0 ? -double(depth) : .55};
            wet += depth > 0;
        }
        for (int i = 0; i < D; ++i)
        {
            rain(i, r);
            p.y[i] *= r.next();
        }
    }
    // 径向源使用等量反向动量对。任一端过浅时只传播另一正交方向的成对冲量。
    static void pairImpulse(double &low, double &high, double requested)
    {
        const double magnitude = std::abs(requested);
        const double direction = std::copysign(1., requested);
        const double capacity = std::max(0., std::min(.25 + low * direction, .25 - high * direction));
        const double change = direction * std::min(magnitude, capacity);
        low -= change;
        high += change;
    }
    void displace(int k, float dose)
    {
        if (k <= N || k >= S - N - 1 || k % N == 0 || k % N == N - 1 || bed[k] < .15f)
        {
            return;
        }
        if (std::min(bed[k - 1], bed[k + 1]) > .1f)
        {
            pairImpulse(conserved[k - 1].hu, conserved[k + 1].hu, dose);
        }
        if (std::min(bed[k - N], bed[k + N]) > .1f)
        {
            pairImpulse(conserved[k - N].hv, conserved[k + N].hv, dose);
        }
    }
    void spray(int k, float strength, Random &r)
    {
        int n = std::min(20, 1 + int(strength * 8));
        for (int j = 0; j < n; ++j)
        {
            int i = next;
            next = (next + 1) % D;
            V dir = unit({r.both(), .4f + 1.1f * r.next(), r.both()});
            p.set(i, at(k) + V{0, h[k] + .045f, 0});
            w.set(i, dir * (1.4f + strength + 1.6f * r.next()));
            ++emitted;
        }
    }
    void step(uint32_t tick, Random &r)
    {
        if (!zenith::water::advance(conserved, N, N, dx, dt))
        {
            throw "invalid shallow water step";
        }
        wet = 0;
        for (int k = 0; k < S; ++k)
        {
            const auto &cell = conserved[k];
            const float surface = cell.h > zenith::water::dryDepth ? float(cell.h + cell.bed) : 0;
            const float motion = std::abs(surface - h[k]) * (dx / dt);
            foam[k] = std::max(0.f, std::max(foam[k] * .975f - .0001f, motion * 1.8f - .009f));
            h[k] = surface;
            bed[k] = float(cell.h);
            u[k] = float(cell.hu);
            v[k] = float(cell.hv);
            wet += cell.h > zenith::water::dryDepth;
        }
        // 每帧轮转五分之一格点，以真实水深和速度同时计算 Froude 与 Weber 准数。
        for (int k = N + int(tick % 5); k < S - N; k += 5)
        {
            if (h[k] < .011f || bed[k] < .001f)
            {
                continue;
            }

            const float speed2 = (u[k] * u[k] + v[k] * v[k]) / (bed[k] * bed[k]);
            const float fr2 = speed2 / (g * bed[k]);
            const float weber = 1000.f * speed2 * dx / .072f;
            if (fr2 > .0036f && weber > 1.f)
            {
                spray(k, std::min(2.6f, 4 * std::sqrt(fr2)), r);
                ++sprayed;
            }
        }
        for (int i = 0; i < D; ++i)
        {
            w.y[i] -= dt * g;
            p.x[i] += dt * w.x[i];
            p.y[i] += dt * w.y[i];
            p.z[i] += dt * w.z[i];
            if (p.y[i] > .48f)
            {
                continue;
            }

            int k = cell(p[i]);
            if (p.y[i] <= h[k])
            {
                displace(k, sat(-w.y[i] * .0009f, 0.f, .018f));
                ++landings;
                rain(i, r);
            }
        }
    }
};
} // namespace ultra
