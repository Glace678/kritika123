#pragma once
#include "ultra_common.hpp"
namespace ultra
{
// Clip the original prism against every Voronoi bisector. Each cut emits a new planar cap.
struct Face
{
    V p[32];
    int size = 0;
    void add(V v)
    {
        if (size >= 32)
        {
            throw "face capacity";
        }
        p[size++] = v;
    }
};
struct Poly
{
    Face faces[28];
    int n = 0;
    void insert(Face f)
    {
        if (n == 28)
        {
            throw "poly capacity";
        }
        faces[n++] = f;
    }
    void init()
    {
        n = 0;
        for (int a = 0; a < 3; ++a)
        {
            for (int sign : {-1, 1})
            {
                V o = along(a, .48f * sign), b = along((a + 1) % 3, .48f), c = along((a + 2) % 3, .48f);
                insert({{o + b + c, o - b + c, o - b - c, o + b - c}, 4});
            }
        }
    }
    void cut(V normal, float dist)
    {
        Face rim{};
        int out = 0;
        for (int i = 0; i < n; i++)
        {
            Face poly = faces[i], result{};
            V a = poly.p[poly.size - 1];
            float da = dot(a, normal) - dist;
            for (int j = 0; j < poly.size; ++j)
            {
                V b = poly.p[j];
                float db = dot(b, normal) - dist;
                if ((da < 0) != (db < 0))
                {
                    V p = a + (b - a) * (da / (da - db));
                    result.add(p);
                    int k = 0;
                    while (k < rim.size && mag2(rim.p[k] - p) > 1e-11f)
                    {
                        ++k;
                    }

                    if (k == rim.size)
                    {
                        rim.add(p);
                    }
                }
                if (db < 0)
                {
                    result.add(b);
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
        if (rim.size < 3)
        {
            return;
        }

        V o{};
        for (int k = 0; k < rim.size; k++)
        {
            o += rim.p[k];
        }
        o = o * (1.f / rim.size);
        V x = unit(rim.p[0] - o), y = unit(cross(normal, x));
        auto az = [&](V a) {
            return std::atan2(dot(a - o, y), dot(a - o, x));
        };
        std::sort(rim.p, rim.p + rim.size, [&](V a, V b) {
            return az(a) < az(b);
        });
        insert(rim);
    }
};
struct Shard
{
    V rest{}, verts[64]{};
    unsigned char triangles[128][3]{};
    int n = 0, t = 0;
    float volume = 0, bound = 0;
    int index(V p)
    {
        for (int i = 0; i < n; ++i)
        {
            if (mag2(verts[i] - p) < 1e-10f)
            {
                return i;
            }
        }

        if (n == 64)
        {
            throw "shard capacity";
        }

        verts[n] = p;
        return n++;
    }
    void compile(const Poly &poly, V site)
    {
        for (int i = 0; i < poly.n; i++)
        {
            const Face &f = poly.faces[i];
            V a = f.p[0];
            for (int j = 1; j < f.size - 1; ++j)
            {
                V b = f.p[j], c = f.p[j + 1];
                float vol = dot(a - site, cross(b - site, c - site)) / 6;
                if (std::abs(vol) < 1.e-13f)
                {
                    continue;
                }

                if (vol < 0)
                {
                    std::swap(b, c);
                    vol = -vol;
                }
                rest += (site + a + b + c) * (.25f * vol);
                volume += vol;
                if (t == 128)
                {
                    throw "triangle capacity";
                }

                triangles[t][0] = index(a);
                triangles[t][1] = index(b);
                triangles[t++][2] = index(c);
            }
        }
        if (volume < 1e-7f || n < 4)
        {
            throw "empty shard";
        }

        rest = rest * (1.f / volume);
        for (int i = 0; i < n; i++)
        {
            verts[i] -= rest;
            bound = std::max(bound, len(verts[i]));
        }
    }
};
struct Fracture
{
    Shard pieces[F]{};
    float total = 0;
    bool broken = false;
    void split(Random &random)
    {
        V seeds[F]{};
        for (auto &q : seeds)
        {
            q = {.46f * random.both(), .46f * random.both(), .46f * random.both()};
        }

        for (int i = 0; i < F; i++)
        {
            Poly cell;
            cell.init();
            for (int j = 0; j < F; j++)
            {
                if (i == j)
                {
                    continue;
                }

                cell.cut(seeds[j] - seeds[i], .5f * (mag2(seeds[j]) - mag2(seeds[i])));
            }
            pieces[i].compile(cell, seeds[i]);
            total += pieces[i].volume;
        }
        if (std::abs(total - .96f * .96f * .96f) > .00002f)
        {
            throw "fragment volume lost";
        }

        broken = true;
    }
};
} // namespace ultra
