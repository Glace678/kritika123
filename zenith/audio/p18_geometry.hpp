// 【模块职责】为自有音频场景建立三角网格 BVH；区分互不相同的遮挡体、边界和共面三角剖分线。
// 【上下游】宿主停流时提供顶点、三角形、材质／实体组；控制侧查询有限线段，不装载原游戏。
// 【不变量】坐标顺序前/左/上、单位米；只计算声音，不能当战斗碰撞；同一厚墙的两面只衰减一次。
// 【修改指南】扩大容量需复核工作集；回调不得遍历、构造场景或做几何求交。
#pragma once
#include <algorithm>
#include <array>
#include <cmath>
#include <cstdint>
#include <limits>

namespace zenith::acoustic18 {
using Index = std::uint32_t;
struct V {
    double x{}, y{}, z{};
    double at(unsigned n) const noexcept {
        if (n == 0) {
            return x;
        }
        if (n == 1) {
            return y;
        }
        return z;
    }
};
inline V operator+(V a, V b) noexcept { return {a.x + b.x, a.y + b.y, a.z + b.z}; }
inline V operator-(V a, V b) noexcept { return {a.x - b.x, a.y - b.y, a.z - b.z}; }
inline V operator*(V a, double s) noexcept { return {a.x * s, a.y * s, a.z * s}; }
inline double dot(V a, V b) noexcept { return a.x * b.x + a.y * b.y + a.z * b.z; }
inline V cross(V a, V b) noexcept {
    return {a.y * b.z - a.z * b.y, a.z * b.x - a.x * b.z, a.x * b.y - a.y * b.x};
}
inline double norm(V a) noexcept { return std::sqrt(dot(a, a)); }
inline V unit(V a) noexcept {
    const double n = norm(a);
    return n > 1e-12 ? a * (1 / n) : V{};
}
inline bool valid(V a) noexcept {
    return std::isfinite(a.x + a.y + a.z) &&
           std::max({std::abs(a.x), std::abs(a.y), std::abs(a.z)}) <= 100000.;
}

struct Bounds {
    V lo{1e30, 1e30, 1e30}, hi{-1e30, -1e30, -1e30};
    void add(V p) noexcept {
        lo = {std::min(lo.x, p.x), std::min(lo.y, p.y), std::min(lo.z, p.z)};
        hi = {std::max(hi.x, p.x), std::max(hi.y, p.y), std::max(hi.z, p.z)};
    }
    bool intersects(V o, V d) const noexcept {
        double near = 0., far = 1.;
        for (unsigned n = 0; n < 3; ++n) {
            double l = lo.at(n) - 1e-8 - o.at(n), h = hi.at(n) + 1e-8 - o.at(n), a = d.at(n);
            if (std::abs(a) < 1e-14) {
                if (l > 0. || h < 0.) {
                    return false;
                }
                continue;
            }
            l /= a;
            h /= a;
            if (l > h) {
                std::swap(l, h);
            }
            near = std::max(near, l);
            far = std::min(far, h);
            if (near > far) {
                return false;
            }
        }
        return true;
    }
};

struct Tri {
    std::array<unsigned, 3> v{};
    unsigned solid{}, mat{};
    V normal{}, center{};
};
struct Edge {
    unsigned a{}, b{}, solid{}, count{};
    V firstNormal{};
    bool bend{};
};
struct Node {
    Bounds volume{};
    unsigned start{}, count{}, left{}, right{};
};
constexpr unsigned max_tri = 512, max_vert = 1024, max_solid = 32;

inline bool on_face(V p, V a, V b, V c) noexcept {
    V e = b - a, f = c - a, v = p - a;
    double ee = dot(e, e), ff = dot(f, f), ef = dot(e, f);
    double det = ee * ff - ef * ef;
    if (det <= 1e-18) {
        return false;
    }
    double u = (dot(v, e) * ff - dot(v, f) * ef) / det, w = (dot(v, f) * ee - dot(v, e) * ef) / det;
    return u >= -1e-8 && w >= -1e-8 && u + w <= 1.00000001;
}
class Mesh {
    std::array<unsigned, max_tri> order{};
    std::array<Node, 2 * max_tri> nodes{};
    unsigned used{};
    void edge(unsigned a, unsigned b, const Tri& t) noexcept {
        if (a > b) {
            std::swap(a, b);
        }
        for (unsigned i = 0; i < edgeCount; i++) {
            auto& q = edges[i];
            if (q.a != a || q.b != b || q.solid != t.solid) {
                continue;
            }
            ++q.count;
            q.bend = q.bend || std::abs(dot(q.firstNormal, t.normal)) < .99999;
            return;
        }
        edges[edgeCount++] = {a, b, t.solid, 1, t.normal, false};
    }
    unsigned node(unsigned start, unsigned triangle_count) noexcept {
        unsigned id = used++;
        Node& n = nodes[id];
        n = Node{};
        n.start = start;
        n.count = triangle_count;
        for (unsigned j = start; j < start + triangle_count; ++j) {
            for (auto v : tri[order[j]].v) {
                n.volume.add(vert[v]);
            }
        }
        if (triangle_count <= 4) {
            return id;
        }
        V span = n.volume.hi - n.volume.lo;
        unsigned axis = 0;
        if (span.y > span.x) {
            axis = 1;
        }
        if (span.z > span.at(axis)) {
            axis = 2;
        }
        unsigned mid = start + triangle_count / 2;
        std::nth_element(order.begin() + start, order.begin() + mid, order.begin() + start + triangle_count,
                         [&](unsigned a, unsigned b) {
                             return tri[a].center.at(axis) < tri[b].center.at(axis);
                         });
        n.count = 0;
        n.left = node(start, triangle_count / 2);
        n.right = node(mid, triangle_count - triangle_count / 2);
        return id;
    }
    bool hits(const Tri& t, V p, V d) const noexcept {
        V a = vert[t.v[0]];
        double denom = dot(t.normal, d);
        if (std::abs(denom) < 1e-12) {
            return false;
        }
        double u = dot(t.normal, a - p) / denom;
        return u > 1e-6 && u < .999999 && on_face(p + d * u, a, vert[t.v[1]], vert[t.v[2]]);
    }

   public:
    std::array<V, max_vert> vert{};
    std::array<Tri, max_tri> tri{};
    std::array<Edge, 3 * max_tri> edges{};
    std::array<int, max_solid> material{};
    unsigned count{}, edgeCount{};
    bool build(const double* xyz, unsigned nv, const Index* faces, unsigned nt) noexcept {
        if (nv > max_vert || nt > max_tri || (nv && !xyz) || (nt && !faces)) {
            return false;
        }
        count = nt;
        used = 0;
        edgeCount = 0;
        material.fill(-1);
        for (unsigned j = 0; j < nv; j++) {
            vert[j] = {xyz[3 * j], xyz[3 * j + 1], xyz[3 * j + 2]};
            if (!valid(vert[j])) {
                return false;
            }
        }
        for (unsigned j = 0; j < nt; j++) {
            const Index* f = faces + 5 * j;
            if (std::max({f[0], f[1], f[2]}) >= nv || f[3] >= max_solid || f[4] > 4) {
                return false;
            }
            Tri& t = tri[j];
            t = {{f[0], f[1], f[2]}, f[3], f[4]};
            if (material[t.solid] >= 0 && material[t.solid] != int(t.mat)) {
                return false;
            }
            material[t.solid] = int(t.mat);
            V a = vert[f[0]], b = vert[f[1]], c = vert[f[2]];
            V normal = cross(b - a, c - a);
            if (norm(normal) < 1e-9) {
                return false;
            }
            t.normal = unit(normal);
            t.center = (a + b + c) * (1. / 3);
            order[j] = j;
            for (unsigned k = 0; k < 3; k++) {
                edge(f[k], f[(k + 1) % 3], t);
            }
        }
        if (nt) {
            node(0, nt);
        }
        return true;
    }
    Index mask(V origin, V target, unsigned& visits) const noexcept {
        if (!count) {
            return 0;
        }
        V d = target - origin;
        std::array<unsigned, 32> stack{};
        unsigned sp = 1;
        Index out = 0;
        while (sp) {
            const Node& n = nodes[stack[--sp]];
            if (!n.volume.intersects(origin, d)) {
                continue;
            }
            if (!n.count) {
                stack[sp++] = n.left;
                stack[sp++] = n.right;
                continue;
            }
            for (unsigned j = n.start; j < n.start + n.count; j++) {
                const Tri& t = tri[order[j]];
                ++visits;
                if (t.mat != 4 && hits(t, origin, d)) {
                    out |= (Index(1) << t.solid);
                }
            }
        }
        return out;
    }
};
}  // namespace zenith::acoustic18
