// 【模块职责】管理旧版刚体、浅水和布料耦合房间的生命周期及连续快照。
// 【上游入口与下游输出】由 kp_create 建房，kp_step 推进状态，kp_snapshot 交付调用者缓冲区。
// 【线程模型与不变量】每间房仅一个写线程；快照只读取物理状态，不记录墙钟。
// 【安全修改指南（供人类与轻量 AI 阅读）】更改 ABI 前核对 C 头和旧版 Python 读者，运行 make check。
#include "rigid.hpp"
#include <cstring>
#include <algorithm>
#include <numbers>
#include <new>

namespace
{
constexpr int N = KP_N, size = N * N, C = KP_CLOTH;
constexpr float dt = body::step, dx = .05f, speed = 2.1f, courant = speed * dt / dx;
static_assert(2 * courant * courant < 1.f);
struct Rand
{
    uint32_t bits;
    float next()
    {
        bits = 1664525 * bits + 1013904223;
        return (bits >> 8) * (1.f / 16777216.f);
    }
};
struct Drop
{
    V p, v;
};
struct Water
{
    alignas(64) float h[size]{}, w[size]{}, damp[size]{};
    V normals[size]{};
    Drop drop[KP_DROPS]{};
    uint64_t landings{};
    // Rectangular reflecting breakwater. Neumann flux on all four faces.
    static bool rock(int x, int z)
    {
        return x >= 172 && x <= 179 && z > 78 && z < 128;
    }
    void reset(Drop &d, Rand &rng, bool rain)
    {
        float angle = rng.next() * 2.f * std::numbers::pi_v<float>, s = rng.next();
        float radial = rain ? .12f : 1.1f + 2.0f * s;
        d.p =
            rain ? V{.2f + 12.f * rng.next(), 1.f + 2.f * s, .2f + 12.f * rng.next()} : V{6.4f, .32f, 6.4f};
        d.v = {radial * std::cos(angle), rain ? -1.8f : 1.8f + 3.1f * rng.next(), radial * std::sin(angle)};
    }
    explicit Water(Rand &rng)
    {
        for (int z = 0; z < N; ++z)
        {
            for (int x = 0; x < N; ++x)
            {
                int edge = std::min({x, z, N - 1 - x, N - 1 - z});
                damp[z * N + x] = rock(x, z) ? 0.f : .995f - .09f * std::max(0.f, 1.f - edge / 20.f);
            }
        }

        for (auto &d : drop)
        {
            reset(d, rng, true);
            d.p.y *= rng.next();
        }
    }
    void impulse(int x, int z, float dose)
    {
        for (int j = -3; j <= 3; ++j)
        {
            for (int i = -3; i <= 3; ++i)
            {
                int k = x + i + (z + j) * N;
                w[k] += dose * std::max(0.f, 1.f - (i * i + j * j) * .1f);
            }
        }
    }
    void step(uint32_t frame, Rand &rng)
    {
        // Sparse impact sources plus continuous ballistic rain, every drop remains dynamic.
        if (frame % 125 == 0)
        {
            impulse(128, 128, 6.2f);
            for (int i = 0; i < 440; ++i)
            {
                reset(drop[i], rng, false);
            }
        }
        for (auto &d : drop)
        {
            d.v.y -= 9.81f * dt;
            d.p += d.v * dt;
            int x = static_cast<int>(d.p.x / dx), z = static_cast<int>(d.p.z / dx);
            if (x < 1 || x >= N - 1 || z < 1 || z >= N - 1)
            {
                reset(d, rng, true);
                continue;
            }
            if (d.p.y <= h[z * N + x])
            {
                if (!rock(x, z))
                {
                    w[z * N + x] += std::clamp(d.v.y * .009f, -.16f, 0.f);
                }

                ++landings;
                reset(d, rng, true);
            }
        }
        constexpr float k = courant * courant / dt;
        for (int j = N + 1; j < size - N - 1; ++j)
        {
            float lap = h[j + 1] + h[j - 1] + h[j + N] + h[j - N] - 4.f * h[j];
            w[j] = (w[j] + k * lap) * damp[j];
        }
        for (int z = 1; z < N - 1; ++z)
        {
            w[z * N] = w[z * N + N - 1] = 0;
        }
        for (int z = 79; z < 128; ++z)
        {
            w[z * N + 171] += k * h[z * N + 171] * damp[z * N + 171];
            w[z * N + 180] += k * h[z * N + 180] * damp[z * N + 180];
        }
        for (int x = 172; x <= 179; ++x)
        {
            w[78 * N + x] += k * h[78 * N + x] * damp[78 * N + x];
            w[128 * N + x] += k * h[128 * N + x] * damp[128 * N + x];
        }
        for (int i = 0; i < size; ++i)
        {
            h[i] = (h[i] + dt * w[i]) * (.9f + .1f * damp[i]);
        }

        for (int j = N + 1; j < size - N - 1; ++j)
        {
            normals[j] = unit({h[j - 1] - h[j + 1], 2 * dx, h[j - N] - h[j + N]});
        }
    }
};
struct Link
{
    int a, b;
    float rest, alpha, lambda;
};
struct Cloth
{
    static constexpr int cols = 32, rows = C / cols;
    V p[C]{}, old[C]{};
    std::vector<Link> links;
    std::array<V, 24> hair{}, last{};
    Cloth()
    {
        auto link = [&](int a, int b, float compliance) {
            links.push_back({a, b, std::sqrt(mag2(p[a] - p[b])), compliance / (dt * dt), 0});
        };
        for (int i = 0; i < C; ++i)
        {
            int x = i % cols, y = i / cols;
            float t = x * (2.f * std::numbers::pi_v<float> / cols), r = .285f + y * .019f;
            p[i] = old[i] = {r * std::cos(t), 1.22f - y * .051f, r * std::sin(t)};
        }
        for (int i = 0; i < C; ++i)
        {
            int right = i / cols * cols + (i + 1) % cols;
            link(i, right, 1.e-6f);
            if (i >= cols)
            {
                link(i, i - cols, 1.e-7f);
                link(i, right - cols, 5.e-6f);
                link(i - cols, right, 5.e-6f);
            }
            if (i >= 2 * cols)
            {
                link(i, i - 2 * cols, 1.e-4f);
            }
        }
        for (int i = 0; i < 24; ++i)
        {
            last[i] = hair[i] = V{0, 1.8f - i * .039f, -.3f};
        }
    }
    static void project(V &q, float radius)
    {
        V axis{0, std::clamp(q.y, .33f, 1.46f), 0};
        V diff = q - axis;
        if (mag2(diff) < radius * radius)
        {
            q = axis + (mag2(diff) > 1.e-16f ? unit(diff) : along(0)) * radius;
        }
    }
    void step(uint32_t frame)
    {
        float t = frame * dt, wind = 5.3f * std::sin(4 * t), swing = std::sin(7 * t);
        // A short tangential acceleration models a fast slash; only the belt is kinematic.
        for (int i = cols; i < C; ++i)
        {
            V now = p[i], a{wind, -9.81f, 1.65f};
            if (frame % 120 < 16)
            {
                a += V{-now.z, 0, now.x} * (swing * 85.f);
            }

            p[i] += (now - old[i]) * .988f + a * (dt * dt);
            old[i] = now;
        }
        for (int i = 1; i < 24; ++i)
        {
            V q = hair[i];
            hair[i] += (q - last[i]) * .98f + V{wind + swing * 6, -9.81f, 0} * (dt * dt);
            last[i] = q;
        }
        for (auto &c : links)
        {
            c.lambda = 0;
        }

        for (int pass = 0; pass < 4; ++pass)
        {
            for (auto &c : links)
            {
                if (c.a < cols && c.b < cols)
                {
                    continue;
                }

                V d = p[c.a] - p[c.b];
                float length = std::sqrt(std::max(1.e-14f, mag2(d)));
                float wa = c.a >= cols, wb = c.b >= cols;
                float dl = (-length + c.rest - c.alpha * c.lambda) / (wa + wb + c.alpha);
                c.lambda += dl;
                V change = d * (dl / length);
                p[c.a] += change * wa;
                p[c.b] -= change * wb;
            }
            for (int i = cols; i < C; ++i)
            {
                project(p[i], .251f);
            }

            for (int i = 1; i < 24; ++i)
            {
                hair[i] = hair[i - 1] + unit(hair[i] - hair[i - 1]) * .039f;
                project(hair[i], .27f);
            }
        }
    }
};
} // namespace
struct kp_world
{
    uint32_t tick = 0;
    Rand rng;
    body::Rigid rigid;
    Water water;
    Cloth cloth;
    kp_world(uint32_t seed, bool scalar) : rng{seed}, rigid(scalar), water(rng)
    {
        if (rigid.tree.nodes.empty() || (scalar && rigid.lane != 1))
        {
            throw "invalid rigid body backend";
        }
    }
};
extern "C" kp_world *kp_create(uint32_t seed, int scalar)
{
    try
    {
        return new kp_world(seed, scalar != 0);
    }
    catch (...)
    {
        return nullptr;
    }
}
extern "C" void kp_destroy(kp_world *w)
{
    delete w;
}
extern "C" int kp_simd(const kp_world *w)
{
    return w ? w->rigid.lane : 0;
}
extern "C" int kp_step(kp_world *w)
{
    if (!w)
    {
        return 0;
    }

    try
    {
        w->rigid.tick(w->tick);
        w->water.step(w->tick, w->rng);
        w->cloth.step(w->tick);
        ++w->tick;
        return 1;
    }
    catch (...)
    {
        return 0;
    }
}
extern "C" int kp_splash(kp_world *w, int x, int z, float e)
{
    if (!w || x < 4 || z < 4 || x >= N - 4 || z >= N - 4 || !std::isfinite(e) || std::abs(e) > 10.f)
    {
        return 0;
    }

    w->water.impulse(x, z, e);
    return 1;
}
extern "C" uint64_t kp_counter(const kp_world *world, int index)
{
    if (!world)
    {
        return 0;
    }
    switch (index)
    {
    case 0: return world->tick;
    case 1: return world->water.landings;
    case 2: return world->rigid.collisions;
    default: return 0;
    }
}

namespace
{
template <class Sink>
void visitSnapshot(const kp_world &world, Sink put)
{
    static_assert(sizeof(V) == 12 && sizeof(Drop) == 24);
    put(world.tick);
    put(world.rng.bits);
    put(world.water.h);
    put(world.water.w);
    put(world.water.normals);
    put(world.water.drop);
    put(world.cloth.p);
    put(world.cloth.old);
    put(world.cloth.hair);
    put(world.cloth.last);
    for (auto &axis : world.rigid.p.c)
    {
        put(axis.f);
    }

    // kp_snapshot 为旧显示/对比接口；保持字节序与单精度字段宽度。
    world.rigid.v.preview(put);

    for (auto &c : world.rigid.cache)
    {
        put(c.a);
        put(c.b);
        put(c.n);
        put(c.depth);
        put(float(c.impulse));
        put(ultra::renderValue(c.friction));
    }
    put(world.rigid.collisions);
    put(world.water.landings);
}

// All array extents belong to the public fixed snapshot layout, never to a simulation value.
size_t snapshotSize(const kp_world &world)
{
    static const size_t required = [&world] {
        size_t bytes = 0;
        visitSnapshot(world, [&bytes](const auto &field) { bytes += sizeof(field); });
        return bytes;
    }();
    return required;
}
} // namespace

extern "C" size_t kp_snapshot(const kp_world *world, void *output, size_t capacity)
{
    if (!world)
    {
        return 0;
    }
    const size_t required = snapshotSize(*world);
    if (!output || capacity < required)
    {
        return required;
    }
    auto *next = static_cast<char *>(output);
    visitSnapshot(*world, [&next](const auto &field) {
        std::memcpy(next, &field, sizeof(field));
        next += sizeof(field);
    });
    return required;
}
