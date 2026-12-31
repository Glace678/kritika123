// 【模块职责】发布独立原创场景 C 接口，不链接其余房间入口。
// 【上游入口与下游输出】校验全部描述，提交接触与实际世界空间碎片。
// 【线程模型与不变量】调用局部状态，失败不写任一输出。
// 【安全修改指南】禁止将此接口直连客户端报文；上层必须拥有输入和缓冲区。
#include "scene_swing_authored.hpp"
#include <cstddef>
#include <cstdint>
#include <limits>

namespace
{
struct ByteSpan
{
    std::uintptr_t begin;
    std::uintptr_t end;
};

bool makeSpan(const void *ptr, std::size_t bytes, ByteSpan &out) noexcept
{
    const auto base = reinterpret_cast<std::uintptr_t>(ptr);
    if (bytes == 0 || base > std::numeric_limits<std::uintptr_t>::max() - bytes)
    {
        return false;
    }
    out = {base, base + bytes};
    return true;
}

bool anyOverlap(const ByteSpan (&spans)[5]) noexcept
{
    for (std::size_t i = 0; i < 5; ++i)
    {
        for (std::size_t j = i + 1; j < 5; ++j)
        {
            if (spans[i].begin < spans[j].end && spans[j].begin < spans[i].end)
            {
                return true;
            }
        }
    }
    return false;
}

bool buffersDisjoint(const KpuAuthoredGeometry *geometry, const KpuAuthoredJoint *rig,
    uint32_t joints, const KpuAuthoredControl *steps, uint32_t count,
    const KpuAuthoredHit *hits, const KpuAuthoredShard *shards) noexcept
{
    ByteSpan spans[5]{};
    const bool valid =
        makeSpan(geometry, sizeof(KpuAuthoredGeometry), spans[0]) &&
        makeSpan(rig, std::size_t(joints) * sizeof(KpuAuthoredJoint), spans[1]) &&
        makeSpan(steps, std::size_t(count) * sizeof(KpuAuthoredControl), spans[2]) &&
        makeSpan(hits, std::size_t(count) * sizeof(KpuAuthoredHit), spans[3]) &&
        makeSpan(shards, std::size_t(KPU_AUTHORED_SHARDS) * sizeof(KpuAuthoredShard), spans[4]);
    return valid && !anyOverlap(spans);
}

#include <type_traits>

namespace
{
static_assert(sizeof(KpuAuthoredGeometry) == 144);
static_assert(alignof(KpuAuthoredGeometry) == 8);
static_assert(std::is_standard_layout_v<KpuAuthoredGeometry>);
static_assert(std::is_trivially_copyable_v<KpuAuthoredGeometry>);
static_assert(offsetof(KpuAuthoredGeometry, center) == 0);
static_assert(offsetof(KpuAuthoredGeometry, attitude) == 24);
static_assert(offsetof(KpuAuthoredGeometry, half) == 56);
static_assert(offsetof(KpuAuthoredGeometry, rig_origin) == 80);
static_assert(offsetof(KpuAuthoredGeometry, rig_attitude) == 104);
static_assert(offsetof(KpuAuthoredGeometry, seed) == 136);
static_assert(offsetof(KpuAuthoredGeometry, padding) == 140);

static_assert(sizeof(KpuAuthoredJoint) == 48);
static_assert(alignof(KpuAuthoredJoint) == 8);
static_assert(std::is_standard_layout_v<KpuAuthoredJoint>);
static_assert(std::is_trivially_copyable_v<KpuAuthoredJoint>);
static_assert(offsetof(KpuAuthoredJoint, parent) == 0);
static_assert(offsetof(KpuAuthoredJoint, padding) == 4);
static_assert(offsetof(KpuAuthoredJoint, local_point) == 8);
static_assert(offsetof(KpuAuthoredJoint, radius) == 32);
static_assert(offsetof(KpuAuthoredJoint, inverse_inertia) == 40);

static_assert(sizeof(KpuAuthoredControl) == 64);
static_assert(alignof(KpuAuthoredControl) == 8);
static_assert(std::is_standard_layout_v<KpuAuthoredControl>);
static_assert(std::is_trivially_copyable_v<KpuAuthoredControl>);
static_assert(offsetof(KpuAuthoredControl, tick) == 0);
static_assert(offsetof(KpuAuthoredControl, padding) == 4);
static_assert(offsetof(KpuAuthoredControl, from) == 8);
static_assert(offsetof(KpuAuthoredControl, to) == 32);
static_assert(offsetof(KpuAuthoredControl, impulse) == 56);

static_assert(sizeof(KpuAuthoredHit) == 144);
static_assert(alignof(KpuAuthoredHit) == 8);
static_assert(std::is_standard_layout_v<KpuAuthoredHit>);
static_assert(std::is_trivially_copyable_v<KpuAuthoredHit>);
static_assert(offsetof(KpuAuthoredHit, tick) == 0);
static_assert(offsetof(KpuAuthoredHit, kind) == 4);
static_assert(offsetof(KpuAuthoredHit, joint) == 8);
static_assert(offsetof(KpuAuthoredHit, shard_count) == 12);
static_assert(offsetof(KpuAuthoredHit, fraction) == 16);
static_assert(offsetof(KpuAuthoredHit, point) == 24);
static_assert(offsetof(KpuAuthoredHit, impulse) == 48);
static_assert(offsetof(KpuAuthoredHit, anchor) == 72);
static_assert(offsetof(KpuAuthoredHit, torque) == 96);
static_assert(offsetof(KpuAuthoredHit, angular_delta) == 120);

static_assert(sizeof(KpuAuthoredShard) == 1928);
static_assert(alignof(KpuAuthoredShard) == 8);
static_assert(std::is_standard_layout_v<KpuAuthoredShard>);
static_assert(std::is_trivially_copyable_v<KpuAuthoredShard>);
static_assert(offsetof(KpuAuthoredShard, vertices) == 0);
static_assert(offsetof(KpuAuthoredShard, triangles) == 4);
static_assert(offsetof(KpuAuthoredShard, xyz) == 8);
static_assert(offsetof(KpuAuthoredShard, faces) == 1544);
} // namespace

int kpu_authored_scene_v1(const KpuAuthoredGeometry *geometry, const KpuAuthoredJoint *rig,
    uint32_t joints, const KpuAuthoredControl *steps, uint32_t count,
    KpuAuthoredHit *hits, KpuAuthoredShard *shards)
{
    using namespace ultra::authored;
    static_assert(ultra::F == KPU_AUTHORED_SHARDS);
    if (!geometry || !rig || !joints || joints > KPU_AUTHORED_JOINTS ||
        !steps || !count || count > KPU_AUTHORED_STEPS || !hits || !shards)
    {
        return -1;
    }
    if (!buffersDisjoint(geometry, rig, joints, steps, count, hits, shards))
    {
        return -1;
    }
    try
    {
        Scene scene(*geometry);
        if (!scene.bind(*geometry, rig, joints) || !controlsValid(steps, count))
        {
            return -1;
        }
        ultra::Random random{geometry->seed};
        std::array<KpuAuthoredHit, KPU_AUTHORED_STEPS> frames{};
        for (uint32_t i = 0; i < count; ++i)
        {
            frames[i] = scene.advance(steps[i], rig, joints, random);
        }
        scene.exportShards(shards);
        std::copy_n(frames.data(), count, hits);
        return 0;
    }
    catch (const char *)
    {
        return -2;
    }
    catch (...)
    {
        return -2;
    }
}
