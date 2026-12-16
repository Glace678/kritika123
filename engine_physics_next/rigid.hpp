// 【模块职责】在旧版房间中对定向轴盒执行连续扫掠与热启动二阶锥摩擦求解。
// 【上游入口与下游输出】kp_step 逐帧调用 tick，kp_snapshot 导出位置、速度及冲量缓存。
// 【线程模型与不变量】单房间线程，位置修正不能进入真实动量，标量与向量分支一致。
// 【安全修改指南（供人类与轻量 AI 阅读）】改碰撞或缓存后运行 make check 及 tools/zenith_physics_tests/verify.py。
#pragma once
#include "math3.hpp"
#include "surface_frame.hpp"
#include "kritika_phys_next.h"
#include <array>
#include <vector>
#include <numeric>
#include <limits>
#if defined(__x86_64__) || defined(__i386__)
#include <immintrin.h>
#define KP_INTEL 1
#endif
namespace body
{
using ultra::Motion;
constexpr int B = KP_BODY_COUNT;
using Translation = ultra::Rates<B>;
constexpr float step = 1.f / 120.f;
constexpr V radius{.155f, .155f, .155f};
struct Box
{
    V lo, hi;
    float area() const
    {
        V e = hi - lo;
        return e.x * e.y + e.y * e.z + e.z * e.x;
    }
    Box join(Box b) const
    {
        return {low(lo, b.lo), high(hi, b.hi)};
    }
    bool meets(Box b) const
    {
        return lo.x <= b.hi.x && lo.y <= b.hi.y && lo.z <= b.hi.z && hi.x >= b.lo.x && hi.y >= b.lo.y &&
               hi.z >= b.lo.z;
    }
};
struct Node
{
    Box box;
    int left = -1, right = -1, start = 0, end = 0;
};
struct Accel
{
    std::array<Box, B> boxes{};
    std::array<int, B> order{};
    std::vector<Node> nodes;
    int build(int start, int end)
    {
        int index = static_cast<int>(nodes.size());
        Box whole = boxes[order[start]];
        for (int j = start + 1; j < end; ++j)
        {
            whole = whole.join(boxes[order[j]]);
        }

        nodes.push_back({whole, -1, -1, start, end});
        if (end - start <= 4)
        {
            return index;
        }

        // Exact surface-area splits; build infrequently and refit swept bounds every tick.
        int axis = 0, cut = (start + end) / 2;
        float best = std::numeric_limits<float>::max();
        std::vector<Box> suffix(end - start);
        auto sort = [&](int a) {
            std::sort(order.begin() + start, order.begin() + end, [&](int i, int j) {
                float x = boxes[i].lo.axis(a), y = boxes[j].lo.axis(a);
                return x == y ? i < j : x < y;
            });
        };
        for (int a = 0; a < 3; ++a)
        {
            sort(a);
            Box tail = boxes[order[end - 1]];
            for (int i = end - 1; i > start; --i)
            {
                suffix[i - start] = tail = tail.join(boxes[order[i]]);
            }

            Box head = boxes[order[start]];
            for (int i = start + 1; i < end; ++i)
            {
                head = head.join(boxes[order[i - 1]]);
                float score = (i - start) * head.area() + (end - i) * suffix[i - start].area();
                if (score < best)
                {
                    axis = a;
                    cut = i;
                    best = score;
                }
            }
        }
        sort(axis);
        int left = build(start, cut), right = build(cut, end);
        nodes[index].left = left;
        nodes[index].right = right;
        return index;
    }
    void refit()
    {
        for (auto it = nodes.rbegin(); it != nodes.rend(); ++it)
        {
            Node &n = *it;
            if (n.left >= 0)
            {
                n.box = nodes[n.left].box.join(nodes[n.right].box);
            }

            else
            {
                n.box = boxes[order[n.start]];
                for (int i = n.start + 1; i < n.end; ++i)
                {
                    n.box = n.box.join(boxes[order[i]]);
                }
            }
        }
    }
    template <class F> void pairs(int first, int second, F &f) const
    {
        const Node &a = nodes[first];
        const Node &b = nodes[second];
        if (!a.box.meets(b.box))
        {
            return;
        }

        if (first == second && a.left >= 0)
        {
            pairs(a.left, a.left, f);
            pairs(a.left, a.right, f);
            pairs(a.right, a.right, f);
        }
        else if (a.left >= 0 && (b.left < 0 || a.end - a.start > b.end - b.start))
        {
            pairs(a.left, second, f);
            pairs(a.right, second, f);
        }
        else if (b.left >= 0)
        {
            pairs(first, b.left, f);
            pairs(first, b.right, f);
        }
        else
        {
            for (int i = a.start; i < a.end; ++i)
            {
                for (int j = first == second ? i + 1 : b.start; j < b.end; ++j)
                {
                    if (boxes[order[i]].meets(boxes[order[j]]))
                    {
                        f(order[i], order[j]);
                    }
                }
            }
        }
    }
};

// 本帧重力先推进双精度速度，再把单步位移投影到旧的单精度位置。
// 标量与两条 SIMD 路径在同一个表达式位置舍入，不能把量化结果写回速度。
inline void scalar(float *position, double *rate, double gravity, int start = 0)
{
    for (int i = start; i < B; ++i)
    {
        rate[i] += gravity;
        position[i] += float(rate[i] * step);
    }
}
#ifdef KP_INTEL
__attribute__((target("avx2"))) inline void simd8(float *position, double *rate, double gravity)
{
    static_assert(B % 8 == 0);
    const auto acceleration = _mm256_set1_pd(gravity);
    const auto period = _mm256_set1_pd(step);
    for (int i = 0; i < B; i += 8)
    {
        const auto lower = _mm256_add_pd(_mm256_load_pd(rate + i), acceleration);
        const auto upper = _mm256_add_pd(_mm256_load_pd(rate + i + 4), acceleration);
        _mm256_store_pd(rate + i, lower);
        _mm256_store_pd(rate + i + 4, upper);
        const auto first = _mm256_cvtpd_ps(_mm256_mul_pd(lower, period));
        const auto second = _mm256_cvtpd_ps(_mm256_mul_pd(upper, period));
        const auto displacement = _mm256_set_m128(second, first);
        _mm256_store_ps(position + i, _mm256_add_ps(_mm256_load_ps(position + i), displacement));
    }
}

__attribute__((target("avx512f"))) inline void simd16(float *position, double *rate, double gravity)
{
    const auto acceleration = _mm512_set1_pd(gravity);
    const auto period = _mm512_set1_pd(step);
    int i = 0;
    for (; i + 16 <= B; i += 16)
    {
        for (int axis : {i, i + 8})
        {
            const auto next = _mm512_add_pd(_mm512_load_pd(rate + axis), acceleration);
            _mm512_store_pd(rate + axis, next);
            const auto displacement = _mm512_maskz_cvtpd_ps(0xff, _mm512_mul_pd(next, period));
            const auto prior = _mm256_load_ps(position + axis);
            _mm256_store_ps(position + axis, _mm256_add_ps(prior, displacement));
        }
    }
    scalar(position, rate, gravity, i);
}
#endif
struct alignas(64) Channel
{
    float f[B]{};
};
struct XYZ
{
    Channel c[3];
    V get(int i) const
    {
        return {c[0].f[i], c[1].f[i], c[2].f[i]};
    }
    void set(int i, V x)
    {
        c[0].f[i] = x.x;
        c[1].f[i] = x.y;
        c[2].f[i] = x.z;
    }
};
struct Contact
{
    int a, b;
    V n;
    float depth;
    double impulse = 0;
    Motion friction{};
    ultra::SurfaceFrame frame{};
};
// Slab TOI for the whole relative sweep, not just the end positions.
inline bool sweep(V delta, V travel, V half, float &enter, V &normal)
{
    float leave = 1.f;
    enter = 0.f;
    bool outside = false;
    for (int j = 0; j < 3; ++j)
    {
        float u = delta.axis(j), v = travel.axis(j), h = half.axis(j);
        outside |= std::abs(u) > h;
        if (std::abs(v) < 1e-10f)
        {
            if (std::abs(u) > h)
            {
                return false;
            }
            continue;
        }
        float a = (-h - u) / v, b = (h - u) / v;
        if (a > b)
        {
            std::swap(a, b);
        }

        if (a > enter)
        {
            normal = along(j, v > 0 ? -1.f : 1.f);
            enter = a;
        }
        leave = std::min(b, leave);
        if (enter > leave)
        {
            return false;
        }
    }
    return outside && enter >= 0.f && enter <= 1.f;
}
struct Rigid
{
    XYZ p;
    Translation v;
    Accel tree;
    std::vector<Contact> contacts;
    std::array<Contact, B * 4> cache{};
    int lane = 1;
    uint64_t collisions = 0;
    explicit Rigid(bool scalar_only)
    {
        (void)scalar_only;
#ifdef KP_INTEL
        if (!scalar_only)
        {
            if (__builtin_cpu_supports("avx512f"))
            {
                lane = 16;
            }
            else if (__builtin_cpu_supports("avx2"))
            {
                lane = 8;
            }
        }

#endif
        tree.nodes.reserve(B * 2);
        contacts.reserve(B * 2);
        for (int i = 0; i < B; ++i)
        {
            V a{.6f * (i % 25), .25f + .51f * (i / 500), .6f * ((i / 25) % 20)};
            p.set(i, a);
            tree.boxes[i] = {a - radius, a + radius};
            tree.order[i] = i;
        }
        tree.build(0, B);
    }
    static int slot(int a, int b)
    {
        return (a * 61 + (b + 1) * 389) % (4 * B);
    }
    void add(int a, int b, V n, float depth)
    {
        Contact c{a, b, n, depth};
        c.frame = ultra::SurfaceFrame::from(n);
        auto cached = cache[slot(a, b)];
        if (cached.a == a && cached.b == b && dot(cached.n, n) > .99f)
        {
            c.impulse = cached.impulse * .9;
            c.friction = c.frame.tangent(cached.friction) * .9;
        }
        contacts.push_back(c);
    }
    void pair(int a, int b, const XYZ &prev)
    {
        V d = p.get(a) - p.get(b), before = prev.get(a) - prev.get(b), n{};
        V h = radius * 2.f;
        float t;
        if (sweep(before, d - before, h, t, n))
        {
            float overshoot = dot((d - before) * (1 - t), n) * .5f;
            p.set(a, p.get(a) - n * overshoot);
            p.set(b, p.get(b) + n * overshoot);
            add(a, b, n, 0);
            return;
        }
        int axis = 0;
        float penetration = h.x - std::abs(d.x);
        for (int i = 1; i < 3; ++i)
        {
            float space = h.axis(i) - std::abs(d.axis(i));
            if (space < penetration)
            {
                axis = i;
                penetration = space;
            }
        }
        if (penetration >= 0)
        {
            add(a, b, along(axis, d.axis(axis) < 0 ? -1.f : 1.f), penetration);
        }
    }
    void apply(const Contact &c, Motion impulse)
    {
        v.set(c.a, v[c.a] + impulse);
        if (c.b >= 0)
        {
            v.set(c.b, v[c.b] - impulse);
        }
    }
    // 所有平移刚体质量均为 1 kg，动能 kinetic energy [J] 只取真实速度。
    double energy() const
    {
        double total = 0;
        for (int i = 0; i < B; ++i)
        {
            const Motion speed = v[i];
            total += speed.dot(speed);
        }
        return .5 * total;
    }
    void relax()
    {
        for (int pass = 0; pass < 6; ++pass)
        {
            for (auto &c : contacts)
            {
                // 只有平动时局部 W 恰是对角阵；静止地面不提供额外逆质量。
                const double stepMass = c.b < 0 ? 1.0 : .5;
                const Motion relative = v[c.a] - (c.b < 0 ? Motion{} : v[c.b]);
                apply(c, c.frame.update(relative, stepMass, c.impulse, c.friction));
            }
        }
    }
    void resetImpulses(const Translation &start)
    {
        v = start;
        for (auto &c : contacts)
        {
            c.impulse = 0;
            c.friction = {};
        }
    }
    void solve()
    {
        const auto start = v;
        const double before = energy();
        for (auto &c : contacts)
        {
            apply(c, c.frame.normal * c.impulse + c.friction);
            const V shift = c.n * (.78f * std::max(0.f, c.depth - .0002f) * (c.b < 0 ? 1.f : .5f));
            p.set(c.a, p.get(c.a) + shift);
            if (c.b >= 0)
            {
                p.set(c.b, p.get(c.b) - shift);
            }
        }
        relax();
        if (energy() > before)
        {
            resetImpulses(start);
            relax();
            if (energy() > before)
            {
                resetImpulses(start);
            }
        }
        for (auto &c : contacts)
        {
            cache[slot(c.a, c.b)] = c;
        }
        collisions += contacts.size();
    }
    void tick(uint32_t frame)
    {
        if (frame % 180 == 0)
        {
            v.set((frame / 180) % B, {.05f, 1.8f, 0});
        }

        XYZ prev = p;
        double *rates[] = {v.x, v.y, v.z};
        for (int a = 0; a < 3; ++a)
        {
            auto pos = p.c[a].f;
            auto vel = rates[a];
            const double g = a == 1 ? -9.81 * step : 0;
#ifdef KP_INTEL
            if (lane == 16)
            {
                simd16(pos, vel, g);
                continue;
            }
            if (lane == 8)
            {
                simd8(pos, vel, g);
                continue;
            }
#endif
            scalar(pos, vel, g);
        }
        contacts.clear();
        for (int i = 0; i < B; ++i)
        {
            V q = p.get(i), old = prev.get(i);
            tree.boxes[i] = {low(q, old) - radius, high(q, old) + radius};
            if (q.y < radius.y)
            {
                add(i, -1, {0, 1, 0}, radius.y - q.y);
            }
        }
        tree.refit();
        auto callback = [&](int a, int b) {
            pair(a, b, prev);
        };
        tree.pairs(0, 0, callback);
        solve();
    }
};
} // namespace body
