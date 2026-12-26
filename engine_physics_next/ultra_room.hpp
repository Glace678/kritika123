// 【模块职责】持有自有物理房间的水面、刚体、布料与可选场景，按固定顺序推进和导出。
// 【上游入口与下游输出】ultra.cpp 调用房间步骤与快照；调用方提供缓冲区，返回完整字节数。
// 【线程模型与不变量】同一房间由拥有者推进；导出字段顺序、版本和算术不变。
// 【修改指南】先核对空缓冲询长、完整/短缓冲、一致性回放、多个房间与布料挂载。
#pragma once

#include "solid.hpp"
#include "textile.hpp"
#include "scene_swing.hpp"
#include "../zenith/physics/fabric_solver.hpp"
#include <memory>
#include "ultra.h"
#include <atomic>
#include <chrono>
#include <cstring>

using namespace ultra;
namespace
{
std::atomic<int> living{0};
using Clock = std::chrono::steady_clock;
struct Room
{
    Random random;
    Water lake;
    Solid blocks;
    Cloth fabric;
    std::unique_ptr<zenith::fabric::Garment> wearable;
    KpuFabricPose samples[2]{};
    bool queued = false;
    Mannequin dolls[R];
    SwingScene scene;
    uint32_t tick = 0;
    uint64_t nanos = 0;
    bool bad = false;
    explicit Room(uint32_t seed) : random{seed}, lake(random), blocks(random)
    {
        for (int i = 0; i < R; ++i)
        {
            dolls[i].seed(i);
        }
    }
    bool advance()
    {
        if (wearable)
        {
            const bool available = queued;
            queued = false;
            if (!available || wearable->advance(samples, 2) != 1)
            {
                return false;
            }
        }
        if (tick % 97 == 0)
        {
            lake.displace(128 * N + 128, .19f);
        }

        if (scene.bound)
        {
            scene.act(blocks, dolls, random);
        }
        blocks.step(lake, random, tick, !scene.bound);
        for (int j = 0; j < R; ++j)
        {
            dolls[j].move(tick, j, lake, !scene.bound);
        }

        fabric.step(tick, lake);
        lake.step(tick, random);
        ++tick;
        if (scene.bound)
        {
            scene.observe(blocks, dolls, tick);
        }
        return true;
    }
    bool valid() const
    {
        if (wearable && (!wearable->now.valid() || wearable->now.steps != uint64_t(tick) * 2))
        {
            return false;
        }
        for (int i = 0; i < S; i++)
        {
            const auto &cell = lake.conserved[i];
            if (!(cell.h >= 0) || !std::isfinite(cell.h + cell.hu + cell.hv + cell.bed))
            {
                return false;
            }
            if (!std::isfinite(lake.h[i] + lake.u[i] + lake.v[i] + lake.foam[i]))
            {
                return false;
            }
        }

        for (int i = 0; i < D; i++)
        {
            if (!finite(lake.p[i] + lake.w[i]))
            {
                return false;
            }
        }

        for (int i = 0; i < C; i++)
        {
            if (!finite(fabric.p[i] + fabric.old[i]))
            {
                return false;
            }
        }

        for (int i = 0; i < L * H; i++)
        {
            if (!finite(fabric.hair[i] + fabric.last[i]))
            {
                return false;
            }
        }

        for (int i = 0; i < blocks.active; i++)
        {
            if (!(std::abs(blocks.orientation[i].norm2() - 1) < 1.e-13))
            {
                return false;
            }
            auto q = blocks.q[i];
            float length = q.s * q.s + mag2(q.a);
            const auto motion = widen(blocks.p[i]) + blocks.v[i] + blocks.w[i];
            if (!std::isfinite(motion.dot(motion)) || !(std::abs(length - 1) < .0001f))
            {
                return false;
            }
        }
        for (const auto &doll : dolls)
        {
            for (auto &b : doll.bone)
            {
                if (!finite(b.p + b.omega + b.v + b.q.a) || !std::isfinite(b.q.s))
                {
                    return false;
                }
            }
        }

        return true;
    }
    uint64_t value(int j) const
    {
        switch (j)
        {
        case 0:
            return tick;
        case 1:
            return nanos;
        case 2:
            return lake.emitted;
        case 3:
            return lake.landings;
        case 4:
            return blocks.hits;
        case 5:
            return blocks.manifolds;
        case 6:
            return blocks.convex;
        case 7:
            return blocks.epa;
        case 8:
            return blocks.unstable;
        case 9:
            return blocks.wasWet;
        case 10:
            return blocks.applied;
        case 11:
            return blocks.asleep;
        case 12:
            return blocks.awake;
        case 13:
            return blocks.active - B;
        case 14:
            return uint64_t(blocks.block.total * 1000000.f);
        case 15:
            return fabric.self;
        case 16:
            return fabric.waterHits;
        case 17:
            return lake.sprayed;
        case 18:
            return lake.wet;
        default:
            return 0;
        }
    }
    template <class Copy> void copyContactsAndShapes(Copy &copy) const
    {
        for (auto &c : blocks.cache)
        {
            copy(c.a);
            copy(c.b);
            copy(c.key);
            copy(float(c.jn));
            copy(renderValue(c.jt));
            copy(c.n);
        }
        for (auto &e : blocks.block.pieces)
        {
            copy(e.verts);
            copy(e.triangles);
            copy(e.n);
            copy(e.t);
            copy(e.volume);
            copy(e.rest);
            copy(e.bound);
        }
    }
    template <class Copy> void saveGarment(Copy &copy) const
    {
        if (!wearable)
        {
            return;
        }
        const auto &model = *wearable;
        const auto &state = model.now;
        constexpr uint32_t tailVersion = 3;
        copy(tailVersion);
        copy(model.material.width);
        copy(model.material.height);
        copy(model.material.length);
        copy(model.material.segment);
        for (auto &shape : model.material.cage)
        {
            copy(shape.radius);
        }
        for (int i = 0; i < model.material.count; ++i)
        {
            copy(model.material.edges[i].rest);
        }
        copy(state.body.origin);
        copy(state.body.right);
        copy(state.body.up);
        copy(state.body.front);
        copy(state.body.marker);
        copy(state.body.wind);
        copy(state.body.roll);
        copy(state.x);
        copy(state.shift);
        copy(state.frame);
        copy(state.previous);
        copy(state.velocity);
        copy(state.steps);
        copy(state.corrections);
        copy(state.pins);
        copy(state.rescues);
        copy(queued);
        copy(samples);
    }
    template <class Copy> void saveScene(Copy &copy) const
    {
        if (!scene.bound)
        {
            return;
        }
        constexpr uint32_t sceneVersion = 5;
        copy(sceneVersion);
        copy(scene.pillar);
        copy(scene.box.half);
        copy(scene.box.inner);
        copy(scene.from);
        copy(scene.to);
        copy(scene.strength);
        copy(scene.pending);
        copy(scene.last);
    }
    template <class Copy, class VectorCopy> void saveBaseState(Copy &copy, VectorCopy &xyz) const
    {
        copy(tick);
        copy(random.state);
        copy(lake.h);
        copy(lake.u);
        copy(lake.v);
        copy(lake.foam);
        xyz(lake.p);
        xyz(lake.w);
        copy(fabric.p);
        copy(fabric.old);
        copy(fabric.hair);
        copy(fabric.last);
        xyz(blocks.p);
        blocks.v.preview(copy);
        blocks.w.preview(copy);
        copy(blocks.q);
        copy(dolls);
        copy(blocks.sleep);
        copy(blocks.quiet);
        copyContactsAndShapes(copy);
        copy(lake.next);
        copy(blocks.rho);
        copy(blocks.inertia);
        copy(blocks.massInv);
        copy(blocks.rad);
        copy(fabric.capsules);
        for (auto &tube : fabric.cage)
        {
            copy(tube.a);
            copy(tube.b);
            copy(tube.radius);
        }
        for (int i = 2; i <= 18; ++i)
        {
            copy(value(i));
        }
    }
    template <class Copy, class VectorCopy> void saveVersionedState(Copy &copy, VectorCopy &xyz) const
    {
        constexpr uint32_t stateVersion = 2;
        static_assert(sizeof(zenith::physics::Rotation) == 4 * sizeof(double));
        copy(stateVersion);
        copy(blocks.orientation);
        static_assert(sizeof(KpuWaterCell) == 4 * sizeof(double));
        copy(lake.conserved);
        saveGarment(copy);
        // 保留旧字段顺序；本地诊断尾区包含接触积分状态，不改变网络包。
        constexpr uint32_t ratesVersion = 4;
        copy(ratesVersion);
        xyz(blocks.v);
        xyz(blocks.w);
        for (const auto &point : blocks.cache)
        {
            copy(point.jn);
            copy(point.jt);
        }
        saveScene(copy);
    }
    size_t dump(void *dest, size_t n) const
    {
        static_assert(sizeof(V) == 12 && sizeof(Q) == 16 && sizeof(Mannequin::Joint) == 52);
        size_t end = 0;
        auto copy = [&](const auto &a) {
            if (dest && end + sizeof(a) <= n)
            {
                std::memcpy(static_cast<char *>(dest) + end, &a, sizeof(a));
            }

            end += sizeof(a);
        };
        auto xyz = [&](const auto &a) {
            copy(a.x);
            copy(a.y);
            copy(a.z);
        };
        saveBaseState(copy, xyz);
        saveVersionedState(copy, xyz);
        return end;
    }
};
} // namespace
