// 【模块职责】并行求解结构上独立的服饰弹性杆，不改变同束的序列与材料公式。
// 【上游入口与下游输出】原 ConstraintPass 的剪切和 Darboux 约束；写回原位置、标架和 XPBD 乘子。
// 【线程模型与不变量】每个通道属于不同发束或垂带。保留双精度运算顺序和任意截断下的原子推进。
// 【安全修改指南（供人类与轻量 AI 阅读）】只在运行时支持 AVX2 的 GNU x86_64 开启；其他平台保留原解算。
#pragma once

#pragma GCC push_options
#pragma GCC target("avx2")

namespace zenith::fabric::lanes
{
using Pack = __m256d;

inline Pack fill(double x)
{
    return Pack{x, x, x, x};
}

inline Pack root(Pack x)
{
    return _mm256_sqrt_pd(x);
}

struct Triple
{
    Pack x, y, z;

    Triple operator+(Triple b) const
    {
        return {x + b.x, y + b.y, z + b.z};
    }
    Triple operator-(Triple b) const
    {
        return {x - b.x, y - b.y, z - b.z};
    }
    Triple operator*(Pack b) const
    {
        return {x * b, y * b, z * b};
    }
    Triple scaled(Triple b) const
    {
        return {x * b.x, y * b.y, z * b.z};
    }
    Pack dot(Triple b) const
    {
        return x * b.x + y * b.y + z * b.z;
    }
    Triple cross(Triple b) const
    {
        return {y * b.z - z * b.y, z * b.x - x * b.z, x * b.y - y * b.x};
    }

    static Triple read(const std::array<Vector, 4> &v)
    {
        return {Pack{v[0].x, v[1].x, v[2].x, v[3].x},
                Pack{v[0].y, v[1].y, v[2].y, v[3].y},
                Pack{v[0].z, v[1].z, v[2].z, v[3].z}};
    }

    Vector lane(unsigned i) const
    {
        return {x[i], y[i], z[i]};
    }
};

struct Orient
{
    Pack scalar;
    Triple axis;

    Orient inverse() const
    {
        return {scalar, axis * fill(-1.)};
    }

    Orient operator*(Orient b) const
    {
        return {scalar * b.scalar - axis.dot(b.axis),
                axis * b.scalar + b.axis * scalar + axis.cross(b.axis)};
    }

    Triple apply(Triple value) const
    {
        return value + axis.cross(value * scalar + axis.cross(value)) * fill(2.);
    }

    Orient update(Triple rotation) const
    {
        const auto out = *this * Orient{fill(1.), rotation * fill(.5)};
        const Pack scale = fill(1.) / root(out.scalar * out.scalar + out.axis.dot(out.axis));
        return {out.scalar * scale, out.axis * scale};
    }

    static Orient read(const std::array<Rotation, 4> &r)
    {
        return {Pack{r[0].scalar, r[1].scalar, r[2].scalar, r[3].scalar},
                Triple::read({r[0].axis, r[1].axis, r[2].axis, r[3].axis})};
    }

    Rotation lane(unsigned i) const
    {
        return {scalar[i], axis.lane(i)};
    }
};

inline Triple turn(Orient q)
{
    Pack sign{q.scalar[0] < 0. ? -1. : 1.,
              q.scalar[1] < 0. ? -1. : 1.,
              q.scalar[2] < 0. ? -1. : 1.,
              q.scalar[3] < 0. ? -1. : 1.};
    const auto v = q.axis * sign;
    const Pack x = v.dot(v);
    Pack k = fill(63. / 2816.);
    k = fill(35. / 1152.) + x * k;
    k = fill(5. / 112.) + x * k;
    k = fill(3. / 40.) + x * k;
    k = fill(1. / 6.) + x * k;
    auto out = v * (fill(2.) + x * (fill(2.) * k));
    for (unsigned lane = 0; lane < 4; ++lane)
    {
        if (!(x[lane] < .0025))
        {
            const Vector exact = logTurn(q.lane(lane));
            out.x[lane] = exact.x;
            out.y[lane] = exact.y;
            out.z[lane] = exact.z;
        }
    }
    return out;
}

inline Triple clampInertia(Triple delta)
{
    constexpr double limit = .3;
    const Pack square = delta.dot(delta);
    const Pack active = _mm256_cmp_pd(square, fill(limit * limit), _CMP_GT_OQ);
    // 非活跃道不用真实分母，避免在零向量上做除零；最终原位选回未改的二进制值。
    const Pack denom = _mm256_blendv_pd(fill(1.), square, active);
    const auto scaled = delta * (fill(limit) / root(denom));
    return {_mm256_blendv_pd(delta.x, scaled.x, active),
            _mm256_blendv_pd(delta.y, scaled.y, active),
            _mm256_blendv_pd(delta.z, scaled.z, active)};
}

struct Batch
{
    std::array<Triple, knots> x;
    std::array<Orient, pieces> q;
    std::array<Triple, pieces> shearImpulse;
    std::array<Triple, pieces> bendImpulse;
    Pack length;

    void shear(int k)
    {
        const bool first = k == 0;
        const Triple direction = q[k].apply({fill(0.), fill(-1.), fill(0.)});
        const Triple error = x[k + 1] - x[k] - direction * length;
        constexpr double alpha = 9.e-8 / (tick * tick);
        const Triple rhs = error + shearImpulse[k] * fill(alpha);
        const Triple along = direction * rhs.dot(direction);
        const double linear = first ? 1. : 2.;
        const double angular = first ? 0. : .7;
        const Triple change = along * fill(-1. / (linear + alpha))
            + (rhs - along) * fill(-1. / (linear + angular + alpha));
        shearImpulse[k] = shearImpulse[k] + change;
        x[k + 1] = x[k + 1] + change;
        if (!first)
        {
            x[k] = x[k] - change;
            const Triple world = direction.cross(change) * (fill(-angular) / length);
            q[k] = q[k].update(q[k].inverse().apply(world));
        }
    }

    void bend(int k)
    {
        const bool fixed = k == 1;
        const Orient previous = q[k - 1];
        const Orient current = q[k];
        const Triple error = turn(previous.inverse() * current);
        constexpr double flex = 1.7e-5 / (tick * tick);
        constexpr double spin = 7.e-6 / (tick * tick);
        const double w = fixed ? 1. : 2.;
        const auto residual = error + bendImpulse[k].scaled({fill(flex), fill(spin), fill(flex)});
        const auto change = residual.scaled(
            {fill(-1. / (w + flex)), fill(-1. / (w + spin)), fill(-1. / (w + flex))});
        bendImpulse[k] = bendImpulse[k] + change;
        if (!fixed)
        {
            q[k - 1] = previous.update(change * fill(-1.));
        }
        q[k] = current.update(current.inverse().apply(previous.apply(change)));
    }
};

struct Program
{
    std::array<Batch, 2> batch;
    static constexpr std::array<std::array<int, 4>, 2> strands{{{0, 1, 2, 3}, {4, 5, 4, 5}}};

    template <class Source>
    static auto load(const Source &source, const std::array<int, 4> &ids, int offset, int step, int k)
    {
        return std::array{source[offset + step * ids[0] + k], source[offset + step * ids[1] + k],
                          source[offset + step * ids[2] + k], source[offset + step * ids[3] + k]};
    }

    static Orient startDirector(const std::array<Rotation, 4> &current,
                                const std::array<Rotation, 4> &previous)
    {
        const auto old = Orient::read(current);
        const auto prior = Orient::read(previous);
        const auto delta = turn(prior.inverse() * old) * fill(.93);
        return old.update(clampInertia(delta));
    }

    void prepareInertia(const Frames &q, Frames &previous, const Pattern &p, Rotation root)
    {
        const auto fixed = Orient::read({root, root, root, root});
        for (unsigned group = 0; group < batch.size(); ++group)
        {
            auto &lane = batch[group];
            const auto &ids = strands[group];
            const unsigned count = group == 0 ? 4 : 2;
            lane.length = Pack{p.segment[ids[0]], p.segment[ids[1]], p.segment[ids[2]], p.segment[ids[3]]};
            for (int k = 0; k < pieces; ++k)
            {
                const auto current = load(q, ids, 0, pieces, k);
                lane.q[k] = fixed;
                if (k != 0)
                {
                    lane.q[k] = startDirector(current, load(previous, ids, 0, pieces, k));
                }
                // 每束每段只消费同一位置的旧标架，额外复制道不写回。
                for (unsigned i = 0; i < count; ++i)
                {
                    previous[ids[i] * pieces + k] = current[i];
                }
                lane.shearImpulse[k] = Triple{fill(0.), fill(0.), fill(0.)};
                lane.bendImpulse[k] = Triple{fill(0.), fill(0.), fill(0.)};
            }
        }
    }

    static void solvePositions(Batch &lane, Nodes &x, const std::array<int, 4> &ids, unsigned count)
    {
        for (int k = 0; k < knots; ++k)
        {
            lane.x[k] = Triple::read(load(x, ids, panel, knots, k));
        }
        for (int k = 0; k < pieces; ++k)
        {
            lane.shear(k);
        }
        for (int k = 1; k < pieces; ++k)
        {
            lane.bend(k);
        }
        for (unsigned i = 0; i < count; ++i)
        {
            const int vertex = panel + ids[i] * knots;
            for (int k = 0; k < knots; ++k)
            {
                x[vertex + k] = lane.x[k].lane(i);
            }
        }
    }

    void solve(Nodes &x)
    {
        solvePositions(batch[0], x, strands[0], 4);
        solvePositions(batch[1], x, strands[1], 2);
    }

    void store(Frames &q) const
    {
        for (unsigned group = 0; group < batch.size(); ++group)
        {
            const auto &lane = batch[group];
            const auto &ids = strands[group];
            const unsigned count = group == 0 ? 4 : 2;
            for (unsigned i = 0; i < count; ++i)
            {
                const int first = ids[i] * pieces;
                for (int k = 0; k < pieces; ++k)
                {
                    q[first + k] = lane.q[k].lane(i);

                }
            }
        }
    }
};
}

#pragma GCC pop_options
