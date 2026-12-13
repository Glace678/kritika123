#pragma once
#include "rigid.hpp"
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
    Q advance(V omega, float delta = dt) const
    {
        return (Q{1, omega * (.5f * delta)} * *this).normal();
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
    // Staggered linearised shallow-water equations; u,v are depth-integrated face flux.
    alignas(64) float h[S]{}, u[S]{}, v[S]{}, bu[S]{}, bv[S]{}, bed[S]{}, fade[S]{}, foam[S]{};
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
            // A sloped shelf plus a dry breakwater. Dry faces have zero flux.
            float depth = sat((edge - 2) * .024f, 0.f, .39f);
            if (x >= 172 && x < 179 && z > 78 && z < 128)
            {
                depth = 0;
            }

            bed[k] = depth;
            fade[k] = depth == 0 ? 0 : .996f - .09f * std::max(0.f, 1 - edge / 20.f);
            wet += depth > 0;
        }
        for (int k = N; k < S - 1; ++k)
        {
            bu[k] = (g * dt / dx) * std::min(bed[k], bed[k - 1]);
            bv[k] = (g * dt / dx) * std::min(bed[k], bed[k - N]);
        }
        for (int i = 0; i < D; ++i)
        {
            rain(i, r);
            p.y[i] *= r.next();
        }
    }
    void displace(int k, float dose)
    {
        if (k <= N || k >= S - N - 1 || bed[k] < .15f)
        {
            return;
        }

        auto add = [&](float &q, float f) {
            q = sat(q + f, -.25f, .25f);
        };
        if (bu[k] > 0)
        {
            add(u[k], -dose);
        }

        if (bu[k + 1] > 0)
        {
            add(u[k + 1], dose);
        }

        if (bv[k] > 0)
        {
            add(v[k], -dose);
        }

        if (bv[k + N] > 0)
        {
            add(v[k + N], dose);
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
        constexpr float c = dt / dx;
        static_assert(2 * c * c * g * .39f < 1);
        for (int k = N; k < S - N; ++k)
        {
            u[k] = (u[k] - bu[k] * (h[k] - h[k - 1])) * fade[k];
            v[k] = (v[k] - bv[k] * (h[k] - h[k - N])) * fade[k];
        }
        for (int k = N; k < S - N; ++k)
        {
            float diff = u[k + 1] - u[k] + v[k + N] - v[k];
            float a = h[k] - c * diff;
            h[k] = std::max(-.95f * bed[k], std::min(a * fade[k], .48f));
            foam[k] = std::max(0.f, std::max(foam[k] * .975f - .0001f, std::abs(diff) * 1.8f - .009f));
        }
        // One phase per tick, tiled scan. |q|² / (g H³) is the local Froude number squared.
        for (int k = N + int(tick % 5); k < S - N; k += 5)
        {
            if (h[k] < .011f)
            {
                continue;
            }

            float water = bed[k] + h[k], fr2 = (u[k] * u[k] + v[k] * v[k]) / (g * water * water * water);
            if (fr2 > .0036f)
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
