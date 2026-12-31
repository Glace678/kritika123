// 【模块职责】以三轮同步 Lloyd 重心更新和双精度 Voronoi 裁剪，生成主房间可滚动的 20 个闭合场景碎块。
// 【上游入口与下游输出】Solid::impact 调用 split；碎块局部顶点、质心、体积和邻接图供刚体与剖面查询。
// 【线程模型与不变量】房间单写；固定容量不在步进中分配，发布前逐块复核渲染精度下的有向半边和体积。
// 【安全修改指南（供人类与轻量 AI 阅读）】变更碎片数时同时修改面、半边容量，复跑主房间与随机平面检查。
#pragma once
#include "ultra_common.hpp"
#include "../zenith/physics/manifold.hpp"
namespace ultra
{
using Site = zenith::physics::Vector;

struct Face
{
    Site p[32];
    int size = 0;
    int peer = -1;

    void add(Site v)
    {
        if (size >= 32)
        {
            throw "face capacity";
        }
        p[size++] = v;
    }

    void addUnique(Site value)
    {
        for (int i = 0; i < size; ++i)
        {
            if ((p[i] - value).maxAbs() < 1.e-11)
            {
                return;
            }
        }
        add(value);
    }

    void orient(Site normal)
    {
        if (size < 3 || size > 32)
        {
            throw "invalid face size";
        }
        Site center{};
        for (int i = 0; i < size; ++i)
        {
            center = center + p[i];
        }
        center = center * (1.0 / size);
        const Site x = p[0] - center;
        const Site y = normal.cross(x);
        auto azimuth = [&](Site point) {
            const Site radial = point - center;
            return std::atan2(radial.dot(y), radial.dot(x));
        };
        std::sort(p, p + size, [&](Site a, Site b) {
            return azimuth(a) < azimuth(b);
        });
    }
};

struct Poly
{
    Face faces[28];
    int n = 0;

    void insert(const Face &f)
    {
        if (n == 28)
        {
            throw "poly capacity";
        }
        faces[n++] = f;
    }

    void init(Site half)
    {
        n = 0;
        const Site axes[] = {{half.x, 0, 0}, {0, half.y, 0}, {0, 0, half.z}};
        for (int a = 0; a < 3; ++a)
        {
            for (double sign : {-1., 1.})
            {
                const Site o = axes[a] * sign;
                const Site b = axes[(a + 1) % 3] * sign;
                const Site c = axes[(a + 2) % 3];
                insert({{o + b + c, o - b + c, o - b - c, o + b - c}, 4});
            }
        }
    }

    void cut(Site normal, double dist, int peer)
    {
        if (n < 0 || n > 28)
        {
            throw "invalid poly face count";
        }
        Face rim{};
        rim.peer = peer;
        int out = 0;
        for (int i = 0; i < n; ++i)
        {
            const Face &poly = faces[i];
            if (poly.size < 3 || poly.size > 32)
            {
                throw "invalid face size";
            }
            Face result{};
            result.peer = poly.peer;
            Site a = poly.p[poly.size - 1];
            double da = a.dot(normal) - dist;
            for (int j = 0; j < poly.size; ++j)
            {
                const Site b = poly.p[j];
                const double db = b.dot(normal) - dist;
                if ((da < 0) != (db < 0))
                {
                    const Site p = a + (b - a) * (da / (da - db));
                    result.addUnique(p);
                    rim.addUnique(p);
                }
                if (db < 0)
                {
                    result.addUnique(b);
                }
                a = b;
                da = db;
            }
            if (result.size >= 3)
            {
                faces[out++] = result;
            }
        }
        n = out;
        if (rim.size >= 3)
        {
            rim.orient(normal);
            insert(rim);
        }
    }

    Site centroid(Site origin) const
    {
        if (n < 0 || n > 28)
        {
            throw "invalid poly face count";
        }
        double volume = 0;
        Site moment{};
        for (int i = 0; i < n; ++i)
        {
            const Face &face = faces[i];
            if (face.size < 3 || face.size > 32)
            {
                throw "invalid face size";
            }
            const Site a = face.p[0];
            for (int j = 1; j + 1 < face.size; ++j)
            {
                const Site b = face.p[j];
                const Site c = face.p[j + 1];
                const double six = (a - origin).dot((b - origin).cross(c - origin));
                if (six < -1.e-13)
                {
                    throw "inverted cell face";
                }
                volume += six;
                moment = moment + (origin + a + b + c) * six;
            }
        }
        if (!(volume > 1.e-12))
        {
            throw "empty cell";
        }
        return moment * (.25 / volume);
    }
};

struct Shard
{
    V rest{}, verts[64]{};
    unsigned char triangles[128][3]{};
    int n = 0, t = 0;
    float volume = 0, bound = 0;
    std::uint32_t neighbors = 0;

    double closedVolume() const
    {
        std::array<zenith::mesh::Edge, 384> edges;
        std::array<zenith::mesh::Index, 384> opposite;
        std::array<zenith::mesh::Fan, 64> fans;
        zenith::mesh::Scratch workspace{edges, opposite, fans};
        auto point = [&](int i) {
            return Site{verts[i].x, verts[i].y, verts[i].z};
        };
        auto face = [&](int i) {
            const auto *p = triangles[i];
            return zenith::mesh::Triangle{p[0], p[1], p[2]};
        };
        return workspace.volume(n, t, point, face);
    }

    int index(Site point, std::array<Site, 64> &unique)
    {
        for (int i = 0; i < n; ++i)
        {
            if ((unique[i] - point).maxAbs() < 1.e-11)
            {
                return i;
            }
        }
        if (n >= 64)
        {
            throw "shard capacity";
        }
        unique[n] = point;
        return n++;
    }

    void compile(const Poly &poly, Site center)
    {
        if (poly.n < 0 || poly.n > 28)
        {
            throw "invalid poly face count";
        }
        *this = Shard{};
        std::array<Site, 64> unique{};
        rest = {float(center.x), float(center.y), float(center.z)};
        for (int i = 0; i < poly.n; ++i)
        {
            const Face &f = poly.faces[i];
            if (f.size < 3 || f.size > 32)
            {
                throw "invalid face size";
            }
            if (f.peer >= F)
            {
                throw "invalid peer index";
            }
            if (f.peer >= 0)
            {
                neighbors |= std::uint32_t{1} << f.peer;
            }
            for (int j = 1; j + 1 < f.size; ++j)
            {
                if (t >= 128)
                {
                    throw "triangle capacity";
                }
                triangles[t][0] = index(f.p[0], unique);
                triangles[t][1] = index(f.p[j], unique);
                triangles[t++][2] = index(f.p[j + 1], unique);
            }
        }
        for (int i = 0; i < n; ++i)
        {
            const auto v = unique[i] - center;
            verts[i] = {float(v.x), float(v.y), float(v.z)};
            bound = std::max(bound, len(verts[i]));
        }
        volume = float(closedVolume());
        if (!(volume > 0))
        {
            throw "shard surface is not a closed oriented manifold";
        }
    }
};

struct FractureBox
{
    Site half{.48, .48, .48};
    Site inner{.46, .46, .46};

    double volume() const
    {
        return (2 * half.x) * (2 * half.y) * (2 * half.z);
    }
};

struct Fracture
{
    static_assert(F < 32);
    Shard pieces[F]{};
    float total = 0;
    bool broken = false;
    double residual[4]{};
    int bonds = 0;

    static void build(Poly &cell, const Site *seeds, int owner, Site half)
    {
        if (!seeds || owner < 0 || owner >= F)
        {
            throw "invalid fracture seed";
        }
        if (!(std::isfinite(half.x) && half.x > 0 && std::isfinite(half.y) && half.y > 0 &&
              std::isfinite(half.z) && half.z > 0))
        {
            throw "invalid fracture bounds";
        }
        cell.init(half);
        const auto a = seeds[owner];
        for (int j = 0; j < F; ++j)
        {
            if (owner != j)
            {
                const auto b = seeds[j];
                cell.cut(b - a, .5 * (b.dot(b) - a.dot(a)), j);
            }
        }
    }

    void split(Random &random, const FractureBox &bounds = FractureBox{})
    {
        if (broken)
        {
            throw "cannot reuse an active fracture";
        }
        if (!validBounds(bounds))
        {
            throw "invalid fracture bounds";
        }
        resetWork();
        try
        {
            splitWork(random, bounds);
        }
        catch (...)
        {
            resetWork();
            throw;
        }
        broken = true;
    }

    void checkGraph()
    {
        for (int i = 0; i < F; ++i)
        {
            for (int j = i + 1; j < F; ++j)
            {
                const bool first = pieces[i].neighbors & (1u << j);
                const bool second = pieces[j].neighbors & (1u << i);
                if (first != second)
                {
                    throw "asymmetric fracture graph";
                }
                if (first)
                {
                    bonds++;
                }
            }
        }
    }

  private:
    static bool validExtent(double half, double inner)
    {
        return std::isfinite(half) && std::isfinite(inner) && half > 0.0 && inner > 0.0 && inner <= half;
    }

    static bool validBounds(const FractureBox &bounds)
    {
        return validExtent(bounds.half.x, bounds.inner.x) && validExtent(bounds.half.y, bounds.inner.y) &&
               validExtent(bounds.half.z, bounds.inner.z) && std::isfinite(bounds.volume()) && bounds.volume() > 0.0;
    }

    void resetWork()
    {
        for (auto &piece : pieces)
        {
            piece = Shard{};
        }
        total = 0;
        for (double &entry : residual)
        {
            entry = 0;
        }
        bonds = 0;
        broken = false;
    }

    void splitWork(Random &random, const FractureBox &bounds)
    {
        std::array<Site, F> seeds;
        for (auto &q : seeds)
        {
            q = {bounds.inner.x * random.both(), bounds.inner.y * random.both(), bounds.inner.z * random.both()};
        }
        std::array<Site, F> centers;
        for (int epoch = 0; epoch <= 3; ++epoch)
        {
            for (int i = 0; i < F; ++i)
            {
                Poly cell;
                build(cell, seeds.data(), i, bounds.half);
                centers[i] = cell.centroid(seeds[i]);
                const Site move = centers[i] - seeds[i];
                residual[epoch] += move.dot(move);
                if (epoch == 3)
                {
                    pieces[i].compile(cell, centers[i]);
                    total += pieces[i].volume;
                }
            }
            seeds = centers;
        }
        checkGraph();
        const double volume = bounds.volume();
        if (std::abs(total - volume) >= 1.e-5 * volume)
        {
            throw "fragment volume lost";
        }
    }
};
} // namespace ultra
