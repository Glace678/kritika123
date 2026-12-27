// 【模块职责】定义 Ultra 布料及人体夹具的本机计算。
// 【上游入口与下游输出】Ultra 世界内部调用 Mannequin 等结构，依赖自有向量和 SIMD 算子。
// 【线程模型与不变量】由所属世界顺序解算，接触与约束状态不在不同世界间借用。
// 【安全修改指南（供人类与轻量 AI 阅读）】调整布料或胶囊笼须跑 ultra_check 与分帧布料复测。
#pragma once
#include <experimental/simd>
#include "ultra_common.hpp"
namespace ultra
{
struct Mannequin
{
    struct Joint
    {
        V p{}, v{}, omega{};
        Q q{};
    };
    Joint bone[J]{};
    static constexpr int parent[J] = {0, 0, 1, 2, 1, 4, 1, 6, 0, 8, 0, 10};
    static constexpr V rest[J] = {{},
                                  {0, .24f, 0},
                                  {0, .23f, 0},
                                  {0, .21f, 0},
                                  {-.23f, .15f, 0},
                                  {-.22f, -.26f, 0},
                                  {.23f, .15f, 0},
                                  {.22f, -.26f, 0},
                                  {-.14f, -.33f, 0},
                                  {0, -.385f, 0},
                                  {.14f, -.33f, 0},
                                  {0, -.385f, 0}};
    void seed(int i)
    {
        const float xOffset = i % 2 ? 1.6f : -1.6f;
        const float zOffset = i / 2 ? 1.6f : -1.6f;
        bone[0].p = {6.4f + xOffset, .82f, 6.4f + zOffset};
        for (int j = 1; j < J; ++j)
        {
            bone[j].p = bone[parent[j]].p + rest[j];
        }
    }
    void move(int frame, int i, Water &water, bool legacyScene)
    {
        float t = frame * dt, s = std::sin(t * 6.f + i);
        auto &hip = bone[0];
        V goal = {6.4f + (i % 2 ? 1.6f : -1.6f) + .15f * s, .8f - .13f * s * s,
                  6.4f + (i / 2 ? 1.6f : -1.6f)};
        hip.v += ((goal - hip.p) * 195.f - hip.v * 19.f + V{0, -g, 0}) * dt;
        hip.p += hip.v * dt;
        if (legacyScene && (frame + 61 * i) % 240 == 0)
        {
            hip.v.x += 1.75f;
            hip.omega.z += 7.5f;
        }
        hip.omega += (hip.q.a * (-50.f) - hip.omega * 6.f) * dt;
        hip.q = hip.q.advance(hip.omega).constrained(.6f, .8f);
        for (int k = 1; k < J; ++k)
        {
            Joint &b = bone[k];
            auto &a = bone[parent[k]];
            float bend = .1f;
            if (k >= 8)
            {
                bend = .52f;
            }
            else if (k >= 4)
            {
                bend = .7f;
            }
            float wanted = bend * (k % 4 < 2 ? s : -s);
            Q goal = a.q * Q::axis({1, 0, 0}, wanted);
            Q error = goal * b.q.conj();
            b.omega += (error.a * (error.s >= 0 ? 180.f : -180.f) - b.omega * 12.f) * dt;
            if (legacyScene && (frame + 61 * i) % 240 == 0)
            {
                b.omega.y += k % 2 ? 11.f : -11.f;
            }

            Q local = a.q.conj() * b.q.advance(b.omega);
            b.q = (a.q * local.constrained(k < 4 ? .45f : 1.15f, .44f)).normal();
            V previous = b.p;
            b.p = a.p + b.q.rotate(rest[k]);
            b.v = (b.p - previous) * (1.f / dt);
            if (k == 9 || k == 11)
            {
                int index = Water::cell(b.p);
                if (b.p.y < water.h[index] + .06f)
                {
                    water.displace(index, sat(-b.v.y * .03f, -.04f, .04f));
                    hip.v.y += sat(water.h[index] + .06f - b.p.y, 0.f, .1f) * 4 * dt;
                }
            }
        }
    }
};
struct Cloth
{
    static constexpr int cols = 32, rows = C / cols;
    static constexpr float ds = dt * .25f;
    struct Edge
    {
        int a, b;
        float rest, effective;
    };
    Edge edges[5 * C];
    int count = 0;
    alignas(64) V p[C]{}, old[C]{}, hair[H * L]{}, last[H * L]{};
    int head[8192]{}, next[C]{}, tag[C]{};
    struct Capsule
    {
        V a, b;
        float radius;
        void project(V &p) const
        {
            V axis = b - a;
            float d = sat(dot(p - a, axis) / std::max(1.e-8f, mag2(axis)), 0.f, 1.f);
            V center = a + axis * d, r = p - center;
            if (mag2(r) < radius * radius)
            {
                p = center + (mag2(r) > 1.e-12f ? unit(r) : along(0)) * radius;
            }
        }
    };
    Capsule cage[8] = {{{0, .23f, 0}, {0, 1.48f, 0}, .235f}};
    int capsules = 1;
    uint64_t self = 0, waterHits = 0;
    struct Band
    {
        int a, b, offset;
        float mass;
        alignas(64) float rest[cols];
    };
    Band bands[4 * rows];
    int nband = 0;
    void band(int a, int b, int offset, float compliance)
    {
        Band &d = bands[nband++];
        d.a = a;
        d.b = b;
        d.offset = offset;
        d.mass = 1.f / ((a >= cols) + (b >= cols) + compliance / (ds * ds));
        for (int x = 0; x < cols; x++)
        {
            d.rest[x] = len(p[a + x] - p[b + (x + offset) % cols]);
        }
    }
    void solve()
    {
        using namespace std::experimental;
        using V4 = fixed_size_simd<float, 4>;
        XYZ<C + 4> pos;
        for (int i = 0; i < C; ++i)
        {
            pos.set(i, p[i]);
        }

        for (int k = 0; k < nband; ++k)
        {
            const Band &d = bands[k];
            int n = d.offset ? 28 : 32;
            for (int j = 0; j < n; j += 4)
            {
                int a = d.a + j, b = d.b + j + d.offset;
                V4 ax(pos.x + a, element_aligned), ay(pos.y + a, element_aligned),
                    az(pos.z + a, element_aligned);
                V4 bx(pos.x + b, element_aligned), by(pos.y + b, element_aligned),
                    bz(pos.z + b, element_aligned);
                auto dx = ax - bx, dy = ay - by, dz = az - bz;
                auto len = sqrt(dx * dx + dy * dy + dz * dz + V4(1.e-18f));
                auto weight = (V4(d.rest + j, element_aligned) - len) * V4(d.mass) / len;
                dx *= weight;
                dy *= weight;
                dz *= weight;
                if (d.a >= cols)
                {
                    (ax + dx).copy_to(pos.x + a, element_aligned);
                    (ay + dy).copy_to(pos.y + a, element_aligned);
                    (az + dz).copy_to(pos.z + a, element_aligned);
                }
                if (d.b >= cols)
                {
                    (bx - dx).copy_to(pos.x + b, element_aligned);
                    (by - dy).copy_to(pos.y + b, element_aligned);
                    (bz - dz).copy_to(pos.z + b, element_aligned);
                }
            }
            for (int j = n; j < cols; j++)
            {
                int a = d.a + j, b = d.b + (j + d.offset) % cols;
                V v = pos[a] - pos[b];
                float len = std::sqrt(mag2(v) + 1e-18f);
                V correction = v * ((d.rest[j] - len) * d.mass / len);
                if (d.a >= cols)
                {
                    pos.set(a, pos[a] + correction);
                }

                if (d.b >= cols)
                {
                    pos.set(b, pos[b] - correction);
                }
            }
        }
        for (int i = cols; i < C; ++i)
        {
            p[i] = pos[i];
        }

        // Ring links share endpoints, so these remain in Gauss-Seidel order.
        for (int j = 0; j < count; ++j)
        {
            const auto &e = edges[j];
            V d = p[e.a] - p[e.b];
            float n = std::sqrt(mag2(d) + 1.e-18f);
            V change = d * ((e.rest - n) * e.effective / n);
            p[e.a] += change;
            p[e.b] -= change;
        }
    }
    Cloth()
    {
        for (int i = 0; i < C; ++i)
        {
            int y = i / cols;
            float a = (i % cols) * (2 * pi / cols), r = .272f + y * .011f + .022f * std::sin(a * 8);
            p[i] = old[i] = {r * std::cos(a), 1.15f - y * .035f, r * std::sin(a)};
        }
        auto link = [&](int a, int b, float compliance) {
            edges[count++] = {a, b, len(p[a] - p[b]),
                              1.f / ((a >= cols) + (b >= cols) + compliance / (ds * ds))};
        };
        for (int i = cols; i < C; ++i)
        {
            int right = i / cols * cols + (i + 1) % cols;
            link(i, right, 2.7e-7f);
        }
        for (int y = cols; y < C; y += cols)
        {
            band(y, y - cols, 0, 1.5e-8f);
            band(y, y - cols, 1, 3.e-6f);
            band(y - cols, y, 1, 3.e-6f);
            if (y >= 2 * cols)
            {
                band(y, y - 2 * cols, 0, 7.8e-6f);
            }
        }
        for (int i = 0; i < H; ++i)
        {
            for (int k = 0; k < L; ++k)
            {
                float t = (i % 24) / 23.f * 3.f + .08f;
                float r = .22f + .016f * k + .025f * (i / 24);
                last[i * L + k] = hair[i * L + k] = {r * std::cos(t), 1.9f - k * .107f, -r * std::sin(t)};
            }
        }
    }
    static unsigned bucket(int key)
    {
        return (uint32_t(key) * 2654435761u) >> 19;
    }

    void separateBucket(int key, V &position)
    {
        for (int other = head[bucket(key)]; other >= 0; other = next[other])
        {
            if (tag[other] != key)
            {
                continue;
            }
            V delta = position - p[other];
            float squared = mag2(delta);
            if (squared >= .000324f)
            {
                continue;
            }
            float distance = std::sqrt(std::max(squared, 1.e-15f));
            V normal = squared > 1e-15f ? delta * (1.f / distance) : along(0);
            V move = normal * ((.018f - distance) * (other >= cols ? .5f : 1));
            position += move;
            if (other >= cols)
            {
                p[other] -= move;
            }
            ++self;
        }
    }
    // Width .05m exceeds two contact radii: each axis reaches one adjacent cell.
    static int adjacent(float position, int cell, int stride)
    {
        return (position + 8) * 20 - cell < .5f ? -stride : stride;
    }

    void separate()
    {
        std::fill_n(head, 8192, -1);
        for (int i = 0; i < C; ++i)
        {
            V position = p[i];
            const int x = int((position.x + 8) * 20);
            const int y = int((position.y + 8) * 20);
            const int z = int((position.z + 8) * 20);
            const int key = x + y * 1024 + z * 1048576;
            if (i >= cols)
            {
                const int dx = adjacent(position.x, x, 1);
                const int dy = adjacent(position.y, y, 1024);
                const int dz = adjacent(position.z, z, 1048576);
                // Keep the original x, then y, then z visitation order for equal contacts.
                for (int cell : {key + dx + dy + dz, key + dx + dy, key + dx + dz, key + dx,
                                 key + dy + dz, key + dy, key + dz, key})
                {
                    separateBucket(cell, position);
                }
                p[i] = position;
            }
            // Include anchors for later moving vertices; use the original pre-contact cell.
            const unsigned slot = bucket(key);
            tag[i] = key;
            next[i] = head[slot];
            head[slot] = i;
        }
    }

    void advanceFabricPoint(int index, float wind, float cut, Water &water)
    {
        const V position = p[index];
        V velocity = (position - old[index]) * .995f;
        V acceleration{wind - position.z * cut, -g, position.x * cut + 2};
        if (position.y < .2f)
        {
            const int cell = Water::cell(position + V{6.4f, 0, 6.4f});
            const float depth = water.h[cell] - position.y;
            if (depth > 0)
            {
                water.displace(cell, -velocity.y * .07f);
                velocity = velocity * .975f;
                acceleration.y += std::min(19.f, depth * 350);
                ++waterHits;
            }
        }
        p[index] += velocity + acceleration * (ds * ds);
        old[index] = position;
    }

    void projectFabricCapsules()
    {
        for (int j = 0; j < capsules; j++)
        {
            for (int i = cols; i < C; ++i)
            {
                cage[j].project(p[i]);
            }
        }
    }

    void advanceHair(float wind, float cut)
    {
        for (int strand = 0; strand < H; ++strand)
        {
            for (int k = 1; k < L; ++k)
            {
                int i = strand * L + k;
                V now = hair[i];
                hair[i] += (now - last[i]) * .986f + V{wind + now.z * cut, -g, -2.f} * (ds * ds);
                hair[i] = hair[i - 1] + unit(hair[i] - hair[i - 1]) * .108f;
                for (int j = 0; j < capsules; ++j)
                {
                    cage[j].project(hair[i]);
                }

                last[i] = now;
            }
        }
    }

    void step(int frame, Water &water)
    {
        float wind = 6 * std::sin(frame * dt * 5),
              cut = frame % 130 < 20 ? 125 * std::sin(frame * dt * 6) : 0;
        for (int s = 0; s < 4; ++s)
        {
            for (int i = cols; i < C; ++i)
            {
                advanceFabricPoint(i, wind, cut, water);
            }
            // Small-steps XPBD: one solve each substep; accumulated multiplier resets per substep.
            solve();
            if (s == 3)
            {
                separate();
            }

            projectFabricCapsules();
            advanceHair(wind, cut);
        }
    }
};
} // namespace ultra
