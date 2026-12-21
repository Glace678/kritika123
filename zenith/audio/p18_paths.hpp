// 【模块职责】控制线程求直接透射、单边绕射与一阶镜像早反射；明确区分几何证据及试听系数。
// 【上下游】注册的自有网格、声源/听者→三频目标、合法最短绕行点和反射时延。
// 【不变量】不把共面剖分线当物体边缘、不穿过额外墙找捷径；这不是完整 UTD 或 568 图证据。
// 【修改指南】材质名可锚定原脚印，声学数值是设计参数，不得标为原始测量。
#pragma once
#include "p18_geometry.hpp"

namespace zenith::acoustic18 {
using Bands = std::array<double, 3>;
constexpr std::array<Bands, 5> trans{
    {{.52, .15, .032}, {.72, .39, .17}, {.42, .11, .048}, {.78, .50, .25}, {1., 1., 1.}}};
constexpr std::array<double, 5> reflect{.34, .23, .38, .15, 0.};
constexpr double sound_speed = 343.2;
struct Echo {
    double meters{}, gain{};
    V point{};
};
struct Result {
    Bands gain{1., 1., 1.};
    double direct{}, around{};
    V corner{}, direction{};
    unsigned rays{}, blocked{}, visits{};
    Index mask{};
    Echo echo{};
};
inline V edge_nearest(V a, V b, V src, V ear) noexcept {
    auto distance = [&](double u) {
        V v = a + (b - a) * u;
        return norm(src - v) + norm(ear - v);
    };
    double left = 0., right = 1.;
    for (unsigned j = 0; j < 22; j++) {
        double k = (right - left) / 3., x = left + k, y = right - k;
        if (distance(x) < distance(y)) {
            right = y;
        } else {
            left = x;
        }
    }
    return a + (b - a) * ((left + right) * .5);
}
inline void diffraction(const Mesh& mesh, V src, V ear, Result& r) noexcept {
    if (!r.mask) {
        return;
    }
    for (unsigned j = 0; j < mesh.edgeCount; j++) {
        const Edge& e = mesh.edges[j];
        if ((e.count != 1 && !e.bend) || !(r.mask & (Index(1) << e.solid))) {
            continue;
        }
        V corner = edge_nearest(mesh.vert[e.a], mesh.vert[e.b], src, ear);
        double d = norm(corner - src) + norm(corner - ear);
        if (r.around > 0. && d >= r.around) {
            continue;
        }
        if (mesh.mask(src, corner, r.visits) || mesh.mask(corner, ear, r.visits)) {
            continue;
        }
        r.around = d;
        r.corner = corner;
    }
}
inline void reflection(const Mesh& mesh, V src, V ear, Result& r) noexcept {
    for (unsigned j = 0; j < mesh.count; j++) {
        const Tri& t = mesh.tri[j];
        if (reflect[t.mat] == 0.) {
            continue;
        }
        V a = mesh.vert[t.v[0]], b = mesh.vert[t.v[1]], c = mesh.vert[t.v[2]];
        double ss = dot(src - a, t.normal), se = dot(ear - a, t.normal);
        if (ss * se <= 1e-8) {
            continue;
        }
        V image = src - t.normal * (2 * ss), delta = image - ear;
        double f = -se / dot(delta, t.normal);
        if (f <= 0. || f >= 1.) {
            continue;
        }
        V p = ear + delta * f;
        double len = norm(delta);
        if (len - r.direct > 40. || (r.echo.meters > 0. && len >= r.echo.meters)) {
            continue;
        }
        if (!on_face(p, a, b, c) || mesh.mask(src, p, r.visits) || mesh.mask(ear, p, r.visits)) {
            continue;
        }
        r.echo = {len, reflect[t.mat] * r.direct / std::max(len, .1), p};
    }
}
inline Bands attenuation(const Mesh& mesh, Index mask) noexcept {
    Bands out{1., 1., 1.};
    for (unsigned i = 0; i < max_solid; ++i) {
        if (!(mask & (Index(1) << i))) {
            continue;
        }
        for (unsigned b = 0; b < 3; b++) {
            out[b] *= trans[mesh.material[i]][b];
        }
    }
    return out;
}
inline Result solve(const Mesh& mesh, V src, V ear, unsigned rays, double aperture) noexcept {
    Result r;
    r.direct = norm(src - ear);
    r.rays = rays;
    r.gain = {};
    r.direction = unit(src - ear);
    V left = unit(cross(r.direction, {0, 0, 1}));
    if (norm(left) < .1) {
        left = {0, 1, 0};
    }
    V up = unit(cross(left, r.direction));
    constexpr double tau = 6.283185307179586;
    r.mask = mesh.mask(src, ear, r.visits);
    diffraction(mesh, src, ear, r);
    for (unsigned k = 0; k < rays; k++) {
        V offset{};
        if (k) {
            double ang = tau * (k - 1) / std::max(1u, rays - 1);
            offset = (left * std::cos(ang) + up * std::sin(ang)) * aperture;
        }
        Index m = k ? mesh.mask(src + offset, ear, r.visits) : r.mask;
        if (m) {
            ++r.blocked;
        }
        auto g = attenuation(mesh, m);
        for (unsigned band = 0; band < 3; band++) {
            r.gain[band] += g[band] / rays;
        }
    }
    if (r.around > 0.) {
        double excess = std::max(0., r.around - r.direct);
        constexpr Bands freq{100., 1000., 6000.};
        for (unsigned b = 0; b < 3; b++) {
            r.gain[b] += (1 - r.gain[b]) * .29 / std::sqrt(1 + 8 * excess * freq[b] / sound_speed);
        }
        double blend = .35 * r.blocked / rays;
        r.direction = unit(r.direction * (1 - blend) + unit(r.corner - ear) * blend);
    }
    reflection(mesh, src, ear, r);
    return r;
}
}  // namespace zenith::acoustic18
