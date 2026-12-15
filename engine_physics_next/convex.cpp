// 【模块职责】实现自有物理 API 的凸体几何支持和距离计算。
// 【上游入口与下游输出】由公开头声明供本机物理调用；使用 math3 做向量几何。
// 【线程模型与不变量】调用内局部状态；注意零方向、退化顶点与支持点选择的确定性。
// 【安全修改指南（供人类与轻量 AI 阅读）】改支持映射后跑 check 的凸体与接触夹具并复查 C ABI。
#include "kritika_phys_next.h"
#include "math3.hpp"
#include <array>
#include <algorithm>
#include <utility>
#include <limits>

namespace
{
struct Hull
{
    const float *v;
    int count;
    V point(int i) const
    {
        return {v[3 * i], v[3 * i + 1], v[3 * i + 2]};
    }
    V extreme(V d) const
    {
        V best = point(0);
        for (int i = 1; i < count; ++i)
        {
            V p = point(i);
            if (dot(p, d) > dot(best, d))
            {
                best = p;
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
            if (!finite(point(i)))
            {
                return false;
            }
        }

        return true;
    }
};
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
    bool advance(V &d)
    {
        if (count == 1)
        {
            d = -p[0];
        }

        else if (count == 2)
        {
            edge(d);
        }

        else if (count == 3)
        {
            triangle(d);
        }

        else
        {
            for (int i = 1; i <= 3; ++i)
            {
                int j = 1 + i % 3, k = 1 + j % 3;
                V normal = cross(p[i] - p[0], p[j] - p[0]);
                if (dot(normal, p[k] - p[0]) > 0)
                {
                    normal = -normal;
                    std::swap(i, j);
                    if (dot(normal, -p[0]) > 0)
                    {
                        auto s = p;
                        p[1] = s[i];
                        p[2] = s[j];
                        triangle(d);
                        return false;
                    }
                    std::swap(i, j);
                    continue;
                }
                if (dot(normal, -p[0]) > 0)
                {
                    auto s = p;
                    p[1] = s[i];
                    p[2] = s[j];
                    triangle(d);
                    return false;
                }
            }
            return true;
        }
        return false;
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

    Scratch<Face, 256> faces;
    auto add = [&](int a, int b, int c) {
        V n = cross(v[b] - v[a], v[c] - v[a]);
        if (mag2(n) < 1e-18f)
        {
            return;
        }

        n = unit(n);
        float h = dot(n, v[a]);
        if (h < 0)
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
} // namespace

extern "C" int kp_convex(const float *a, int na, const float *b, int nb, float *out)
{
    Minkowski support{{a, na}, {b, nb}};
    if (!out || !support.a.valid() || !support.b.valid())
    {
        return -1;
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
                return epa(support, s, out);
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
