// 【模块职责】实现自有物理 API 的凸体几何支持和距离计算。
// 【上游入口与下游输出】由公开头声明供本机物理调用；使用 math3 做向量几何。
// 【线程模型与不变量】调用内局部状态；注意零方向、退化顶点与支持点选择的确定性。
// 【安全修改指南（供人类与轻量 AI 阅读）】改支持映射后跑 check 的凸体与接触夹具并复查 C ABI。
#include "kritika_phys_next.h"
#include "math3.hpp"
#include <array>
#include <algorithm>
#include <cmath>
#include <utility>
#include <limits>

namespace
{
float maxAbs(V v) { return std::max(std::abs(v.x), std::max(std::abs(v.y), std::abs(v.z))); }
bool safe_unit(V v, V &out)
{
    const float peak = finite(v) ? maxAbs(v) : 0.f;
    if (!(peak > 0.f) || !std::isfinite(peak))
    {
        return false;
    }
    int exp = 0;
    std::frexp(peak, &exp);
    const V scaled{std::ldexp(v.x, -exp), std::ldexp(v.y, -exp), std::ldexp(v.z, -exp)};
    const float len2 = mag2(scaled);
    if (!std::isfinite(len2) || !(len2 > 0.f))
    {
        return false;
    }
    const V normalized = scaled * (1.f / std::sqrt(len2));
    const float unitLen2 = mag2(normalized);
    if (!finite(normalized) || unitLen2 < 0.99f || unitLen2 > 1.01f)
    {
        return false;
    }
    out = normalized;
    return true;
}
bool validOutput(V n, float depth)
{
    const float n2 = mag2(n);
    return finite(n) && n2 >= 0.99f && n2 <= 1.01f && std::isfinite(depth) && depth >= 0.f;
}
struct Bounds { V lo, hi; };
struct Hull
{
    const float *v;
    int count;
    V origin{0.f, 0.f, 0.f};
    int scaleExp = 0;
    bool normalized = false;
    V rawPoint(int i) const { return {v[3 * i], v[3 * i + 1], v[3 * i + 2]}; }
    V point(int i) const
    {
        const V p = rawPoint(i);
        if (!normalized)
        {
            return p;
        }
        const V s = p - origin;
        return {std::ldexp(s.x, -scaleExp), std::ldexp(s.y, -scaleExp), std::ldexp(s.z, -scaleExp)};
    }
    Bounds bounds() const
    {
        V lo = rawPoint(0);
        V hi = lo;
        for (int i = 1; i < count; ++i)
        {
            const V p = rawPoint(i);
            lo = low(lo, p);
            hi = high(hi, p);
        }
        return {lo, hi};
    }
    V extreme(V d) const
    {
        V best = point(0);
        float bestDot = dot(best, d);
        for (int i = 1; i < count; ++i)
        {
            V p = point(i);
            const float pd = dot(p, d);
            if (pd > bestDot)
            {
                best = p;
                bestDot = pd;
            }
        }
        return best;
    }
    bool valid() const
    {
        if (!v || count < 4 || count > 65536)
        {
            return false;
        }

        for (int i = 0; i < count; ++i)
        {
            if (!finite(rawPoint(i)))
            {
                return false;
            }
        }

        return true;
    }
};
bool boxesDisjoint(const Bounds &a, const Bounds &b)
{
    return a.hi.x < b.lo.x || b.hi.x < a.lo.x ||
           a.hi.y < b.lo.y || b.hi.y < a.lo.y ||
           a.hi.z < b.lo.z || b.hi.z < a.lo.z;
}
struct Minkowski
{
    Hull a, b;
    V operator()(V d) const
    {
        return a.extreme(d) - b.extreme(-d);
    }
};
struct Simplex
{
    std::array<V, 4> p{};
    int count = 0;
    void push(V vertex)
    {
        for (int i = count; i > 0; --i)
        {
            p[i] = p[i - 1];
        }

        p[0] = vertex;
        ++count;
    }
    void edge(V &d)
    {
        V ab = p[1] - p[0], ao = -p[0];
        if (dot(ab, ao) <= 0)
        {
            count = 1;
            d = ao;
            return;
        }
        count = 2;
        d = cross(cross(ab, ao), ab);
        if (mag2(d) < 1e-18f)
        {
            d = cross(ab, std::abs(ab.x) < std::abs(ab.y) ? along(0) : along(1));
        }
    }
    void triangle(V &d)
    {
        V ab = p[1] - p[0], ac = p[2] - p[0], ao = -p[0], abc = cross(ab, ac);
        if (dot(cross(abc, ac), ao) > 0)
        {
            if (dot(ac, ao) > 0)
            {
                p[1] = p[2];
            }

            edge(d);
        }
        else if (dot(cross(ab, abc), ao) > 0)
        {
            edge(d);
        }

        else
        {
            count = 3;
            d = abc;
            if (dot(d, ao) < 0)
            {
                std::swap(p[1], p[2]);
                d = -d;
            }
        }
    }
    bool outsideFace(int first, int second, int opposite, V &direction)
    {
        V normal = cross(p[first] - p[0], p[second] - p[0]);
        if (dot(normal, p[opposite] - p[0]) > 0)
        {
            normal = -normal;
            std::swap(first, second);
        }
        if (!(dot(normal, -p[0]) > 0))
        {
            return false;
        }
        // Both vertices come from the old tetrahedron, even for the face (2, 1).
        const V firstVertex = p[first], secondVertex = p[second];
        p[1] = firstVertex;
        p[2] = secondVertex;
        triangle(direction);
        return true;
    }

    bool advance(V &direction)
    {
        switch (count)
        {
        case 1:
            direction = -p[0];
            return false;
        case 2:
            edge(direction);
            return false;
        case 3:
            triangle(direction);
            return false;
        default:
            return !outsideFace(1, 2, 3, direction) &&
                   !outsideFace(2, 3, 1, direction) &&
                   !outsideFace(3, 1, 2, direction);
        }
    }
};
// Fixed-capacity EPA workspace. A polytope with 100 vertices needs at most 196 faces.
template <class T, int N> struct Scratch
{
    T pool[N];
    int used = 0;
    T *begin()
    {
        return pool;
    }
    T *end()
    {
        return pool + used;
    }
    T &operator[](int i)
    {
        return pool[i];
    }
    bool empty() const
    {
        return used == 0;
    }
    int size() const
    {
        return used;
    }
    void push_back(T item)
    {
        if (used >= N)
        {
            throw "EPA capacity";
        }
        pool[used++] = item;
    }
    void erase(T *where)
    {
        *where = pool[--used];
    }
};
struct Face
{
    int a, b, c;
    V n;
    float distance;
};
int epa(const Minkowski &support, const Simplex &simplex, float *out)
{
    Scratch<V, 100> v;
    for (V p : simplex.p)
    {
        v.push_back(p);
    }
    V baseNormal{};
    if (!safe_unit(cross(v[1] - v[0], v[2] - v[0]), baseNormal) ||
        std::abs(dot(v[3] - v[0], baseNormal)) <= 1e-6f)
    {
        return -2;
    }

    Scratch<Face, 256> faces;
    auto add = [&](int a, int b, int c) {
        const V raw = cross(v[b] - v[a], v[c] - v[a]);
        V n{};
        if (maxAbs(raw) < 1e-9f || !safe_unit(raw, n))
        {
            return;
        }
        float h = dot(n, v[a]);
        if (!std::isfinite(h))
        {
            return;
        }
        if (h < 0.f)
        {
            n = -n;
            h = -h;
            std::swap(b, c);
        }
        faces.push_back({a, b, c, n, h});
    };
    add(0, 1, 2);
    add(0, 2, 3);
    add(0, 3, 1);
    add(1, 3, 2);
    for (int iteration = 0; iteration < 96 && !faces.empty() && faces.size() < 1024; iteration++)
    {
        auto f = *std::min_element(faces.begin(), faces.end(), [](auto &a, auto &b) {
            return a.distance < b.distance;
        });
        V p = support(f.n);
        if (dot(f.n, p) - f.distance < 1e-5f)
        {
            if (!validOutput(f.n, f.distance))
            {
                return -2;
            }
            out[0] = f.n.x;
            out[1] = f.n.y;
            out[2] = f.n.z;
            out[3] = f.distance;
            return 1;
        }
        Scratch<std::pair<int, int>, 768> edges;
        auto edge = [&](int a, int b) {
            auto it = std::find(edges.begin(), edges.end(), std::pair{b, a});
            if (it == edges.end())
            {
                edges.push_back({a, b});
            }

            else
            {
                edges.erase(it);
            }
        };
        auto finish = std::remove_if(faces.begin(), faces.end(), [&](Face face) {
            if (dot(face.n, p - v[face.a]) < 1e-7f)
            {
                return false;
            }

            edge(face.a, face.b);
            edge(face.b, face.c);
            edge(face.c, face.a);
            return true;
        });
        faces.used = static_cast<int>(finish - faces.begin());
        int index = static_cast<int>(v.size());
        v.push_back(p);
        for (auto [a, b] : edges)
        {
            add(a, b, index);
        }
    }
    return -2;
}
int configureNormalization(Minkowski &support)
{
    const Bounds aBounds = support.a.bounds();
    const Bounds bBounds = support.b.bounds();
    const V lo = low(aBounds.lo, bBounds.lo);
    const V hi = high(aBounds.hi, bBounds.hi);
    const V origin{lo.x * 0.5f + hi.x * 0.5f, lo.y * 0.5f + hi.y * 0.5f, lo.z * 0.5f + hi.z * 0.5f};
    const V halfSpan{hi.x * 0.5f - lo.x * 0.5f, hi.y * 0.5f - lo.y * 0.5f, hi.z * 0.5f - lo.z * 0.5f};
    const float halfExtent = maxAbs(halfSpan);
    if (halfExtent >= 5e-3f && halfExtent <= 5e1f && maxAbs(origin) <= 1e2f)
    {
        return 1;
    }
    if (boxesDisjoint(aBounds, bBounds))
    {
        return 0;
    }
    if (!(halfExtent > 0.f) || !std::isfinite(halfExtent))
    {
        return -2;
    }
    int scaleExp = 0;
    std::frexp(halfExtent, &scaleExp);
    for (Hull *h : {&support.a, &support.b})
    {
        h->origin = origin;
        h->scaleExp = scaleExp;
        h->normalized = true;
    }
    return 1;
}
int finishHit(const Minkowski &support, const Simplex &s, float *out)
{
    float candidate[4]{};
    const int rc = epa(support, s, candidate);
    if (rc != 1)
    {
        return rc;
    }
    const V normal{candidate[0], candidate[1], candidate[2]};
    const float depth = support.a.normalized ? std::ldexp(candidate[3], support.a.scaleExp) : candidate[3];
    if (!validOutput(normal, depth))
    {
        return -2;
    }
    out[0] = normal.x;
    out[1] = normal.y;
    out[2] = normal.z;
    out[3] = depth;
    return 1;
}
} // namespace

extern "C" int kp_convex(const float *a, int na, const float *b, int nb, float *out)
{
    Minkowski support{{a, na}, {b, nb}};
    if (!out || !support.a.valid() || !support.b.valid())
    {
        return -1;
    }
    const int prep = configureNormalization(support);
    if (prep != 1)
    {
        return prep;
    }
    try
    {
        Simplex s;
        V d{1, .173f, .041f};
        for (int i = 0; i < 64; ++i)
        {
            V p = support(d);
            if (dot(p, d) < 0)
            {
                return 0;
            }
            s.push(p);
            if (s.advance(d))
            {
                return finishHit(support, s, out);
            }
            if (!finite(d) || mag2(d) < 1e-20f)
            {
                return -2;
            }
        }
    }
    catch (...)
    {
        return -2;
    }
    return -2;
}
