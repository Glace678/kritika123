// 【模块职责】验证原创场景 C ABI 的五缓冲区重叠守卫、哨兵保护与边界错误码。
// 【上游入口与下游输出】直接调用 kpu_authored_scene_v1，在 ASan/UBSan 下执行断言。
// 【线程模型与不变量】单线程本地栈/堆夹具；失败路径严禁改写输入或输出缓冲区。
// 【安全修改指南】所有别名指针须满足对应结构体对齐要求，避免触发测试自身对齐 UB。
#include "kpu_authored_scene_v1.h"

#include <array>
#include <cassert>
#include <cstddef>
#include <cstdint>
#include <cstdio>
#include <cstring>
#include <vector>

namespace
{
constexpr std::size_t kShardBufBytes = std::size_t(KPU_AUTHORED_SHARDS) * sizeof(KpuAuthoredShard);
constexpr unsigned char kHitSentinel = 0x43;
constexpr unsigned char kShardSentinel = 0x58;
constexpr unsigned char kRawSentinel = 0xA5;

struct SceneFixture
{
    KpuAuthoredGeometry geometry{};
    std::array<KpuAuthoredJoint, 2> rig{};
    std::array<KpuAuthoredControl, 2> steps{};
};

SceneFixture makeValidFixture()
{
    SceneFixture f{};
    f.geometry = {
        {3.0, 3.0, 3.0},
        {1.0, 0.0, 0.0, 0.0},
        {0.25, 0.8, 0.25},
        {9.0, 3.0, 3.0},
        {1.0, 0.0, 0.0, 0.0},
        20261219u,
        0u,
    };
    f.rig[0] = {-1, 0u, {0.0, 0.0, 0.0}, 0.0, 0.0};
    f.rig[1] = {0, 0u, {0.0, 1.0, 0.0}, 0.115, 1.75};
    f.steps[0] = {1u, 0u, {3.0, 3.0, 1.5}, {3.0, 3.0, 4.5}, 9.0};
    f.steps[1] = {2u, 0u, {3.0, 3.0, 1.5}, {3.0, 3.0, 4.5}, 9.0};
    return f;
}

std::size_t alignUp(std::size_t value, std::size_t alignment)
{
    return (value + alignment - 1u) & ~(alignment - 1u);
}

void testValidDisjoint()
{
    const SceneFixture f = makeValidFixture();
    KpuAuthoredHit hits[2]{};
    KpuAuthoredShard shards[KPU_AUTHORED_SHARDS]{};
    std::memset(hits, kHitSentinel, sizeof(hits));
    std::memset(shards, kShardSentinel, sizeof(shards));

    const int rc = kpu_authored_scene_v1(
        &f.geometry, f.rig.data(), 2u, f.steps.data(), 1u, hits, shards);
    assert(rc == 0);
    assert(hits[0].kind == 1u);
    assert(hits[0].shard_count == KPU_AUTHORED_SHARDS);
    assert(shards[0].vertices == 12u);
}

void testAdjacentNonOverlapping()
{
    const SceneFixture f = makeValidFixture();
    const std::size_t hitsBytes = sizeof(KpuAuthoredHit);
    const std::size_t shardOffset = alignUp(hitsBytes, alignof(KpuAuthoredShard));
    alignas(std::max_align_t) std::array<unsigned char, sizeof(KpuAuthoredHit) + 64u + kShardBufBytes> storage{};
    storage.fill(kRawSentinel);

    auto *hits = reinterpret_cast<KpuAuthoredHit *>(storage.data());
    auto *shards = reinterpret_cast<KpuAuthoredShard *>(storage.data() + shardOffset);
    const int rc = kpu_authored_scene_v1(
        &f.geometry, f.rig.data(), 2u, f.steps.data(), 1u, hits, shards);
    assert(rc == 0);
    assert(hits[0].kind == 1u);
    assert(shards[0].vertices == 12u);
}

void testHitsShardsOverlap()
{
    const SceneFixture f = makeValidFixture();
    std::vector<unsigned char> raw(kShardBufBytes + 2u * sizeof(KpuAuthoredHit), kRawSentinel);
    const std::vector<unsigned char> expected = raw;

    // 1) hits 与 shards 完全重叠（同基址）
    auto *shards = reinterpret_cast<KpuAuthoredShard *>(raw.data());
    auto *hitsFull = reinterpret_cast<KpuAuthoredHit *>(raw.data());
    assert(kpu_authored_scene_v1(&f.geometry, f.rig.data(), 2u, f.steps.data(), 1u, hitsFull, shards) == -1);
    assert(raw == expected);

    // 2) hits 与 shards 部分重叠（hits 落在 shards 内部对齐偏移处）
    const std::size_t partialOffset = alignUp(sizeof(KpuAuthoredShard), alignof(KpuAuthoredHit));
    auto *hitsPartial = reinterpret_cast<KpuAuthoredHit *>(raw.data() + partialOffset);
    assert(kpu_authored_scene_v1(&f.geometry, f.rig.data(), 2u, f.steps.data(), 2u, hitsPartial, shards) == -1);
    assert(raw == expected);
}

void testGeometryOverlapWithOutputs()
{
    const SceneFixture f = makeValidFixture();
    std::vector<unsigned char> raw(kShardBufBytes + sizeof(KpuAuthoredGeometry), kRawSentinel);
    std::memcpy(raw.data(), &f.geometry, sizeof(f.geometry));
    const std::vector<unsigned char> expectedRaw = raw;

    KpuAuthoredHit hits[1]{};
    KpuAuthoredShard shards[KPU_AUTHORED_SHARDS]{};
    std::memset(hits, kHitSentinel, sizeof(hits));
    std::memset(shards, kShardSentinel, sizeof(shards));
    std::vector<unsigned char> expectedHits(sizeof(hits), kHitSentinel);
    std::vector<unsigned char> expectedShards(sizeof(shards), kShardSentinel);

    const auto *geoAlias = reinterpret_cast<const KpuAuthoredGeometry *>(raw.data());
    auto *hitsAlias = reinterpret_cast<KpuAuthoredHit *>(raw.data());
    auto *shardsAlias = reinterpret_cast<KpuAuthoredShard *>(raw.data());

    assert(kpu_authored_scene_v1(geoAlias, f.rig.data(), 2u, f.steps.data(), 1u, hitsAlias, shards) == -1);
    assert(raw == expectedRaw);
    assert(std::memcmp(shards, expectedShards.data(), sizeof(shards)) == 0);

    assert(kpu_authored_scene_v1(geoAlias, f.rig.data(), 2u, f.steps.data(), 1u, hits, shardsAlias) == -1);
    assert(raw == expectedRaw);
    assert(std::memcmp(hits, expectedHits.data(), sizeof(hits)) == 0);
}

void testRigOverlapWithOutputs()
{
    const SceneFixture f = makeValidFixture();
    std::vector<unsigned char> raw(kShardBufBytes + sizeof(f.rig), kRawSentinel);
    std::memcpy(raw.data(), f.rig.data(), sizeof(f.rig));
    const std::vector<unsigned char> expectedRaw = raw;

    KpuAuthoredHit hits[1]{};
    KpuAuthoredShard shards[KPU_AUTHORED_SHARDS]{};
    std::memset(hits, kHitSentinel, sizeof(hits));
    std::memset(shards, kShardSentinel, sizeof(shards));
    std::vector<unsigned char> expectedHits(sizeof(hits), kHitSentinel);
    std::vector<unsigned char> expectedShards(sizeof(shards), kShardSentinel);

    const auto *rigAlias = reinterpret_cast<const KpuAuthoredJoint *>(raw.data());
    auto *hitsAlias = reinterpret_cast<KpuAuthoredHit *>(raw.data());
    auto *shardsAlias = reinterpret_cast<KpuAuthoredShard *>(raw.data());

    assert(kpu_authored_scene_v1(&f.geometry, rigAlias, 2u, f.steps.data(), 1u, hitsAlias, shards) == -1);
    assert(raw == expectedRaw);
    assert(std::memcmp(shards, expectedShards.data(), sizeof(shards)) == 0);

    assert(kpu_authored_scene_v1(&f.geometry, rigAlias, 2u, f.steps.data(), 1u, hits, shardsAlias) == -1);
    assert(raw == expectedRaw);
    assert(std::memcmp(hits, expectedHits.data(), sizeof(hits)) == 0);
}

void testStepsOverlapWithOutputs()
{
    const SceneFixture f = makeValidFixture();
    std::vector<unsigned char> raw(kShardBufBytes + sizeof(f.steps), kRawSentinel);
    std::memcpy(raw.data(), f.steps.data(), sizeof(f.steps));
    const std::vector<unsigned char> expectedRaw = raw;

    KpuAuthoredHit hits[1]{};
    KpuAuthoredShard shards[KPU_AUTHORED_SHARDS]{};
    std::memset(hits, kHitSentinel, sizeof(hits));
    std::memset(shards, kShardSentinel, sizeof(shards));
    std::vector<unsigned char> expectedHits(sizeof(hits), kHitSentinel);
    std::vector<unsigned char> expectedShards(sizeof(shards), kShardSentinel);

    const auto *stepsAlias = reinterpret_cast<const KpuAuthoredControl *>(raw.data());
    auto *hitsAlias = reinterpret_cast<KpuAuthoredHit *>(raw.data());
    auto *shardsAlias = reinterpret_cast<KpuAuthoredShard *>(raw.data());

    assert(kpu_authored_scene_v1(&f.geometry, f.rig.data(), 2u, stepsAlias, 1u, hitsAlias, shards) == -1);
    assert(raw == expectedRaw);
    assert(std::memcmp(shards, expectedShards.data(), sizeof(shards)) == 0);

    assert(kpu_authored_scene_v1(&f.geometry, f.rig.data(), 2u, stepsAlias, 1u, hits, shardsAlias) == -1);
    assert(raw == expectedRaw);
    assert(std::memcmp(hits, expectedHits.data(), sizeof(hits)) == 0);
}

void testBoundaryErrorCodes()
{
    const SceneFixture f = makeValidFixture();
    KpuAuthoredHit hits[1]{};
    KpuAuthoredShard shards[KPU_AUTHORED_SHARDS]{};
    std::memset(hits, kHitSentinel, sizeof(hits));
    std::memset(shards, kShardSentinel, sizeof(shards));
    std::vector<unsigned char> expectedHits(sizeof(hits), kHitSentinel);
    std::vector<unsigned char> expectedShards(sizeof(shards), kShardSentinel);

    assert(kpu_authored_scene_v1(nullptr, f.rig.data(), 2u, f.steps.data(), 1u, hits, shards) == -1);
    assert(kpu_authored_scene_v1(&f.geometry, f.rig.data(), 0u, f.steps.data(), 1u, hits, shards) == -1);
    assert(kpu_authored_scene_v1(&f.geometry, f.rig.data(), KPU_AUTHORED_JOINTS + 1u, f.steps.data(), 1u, hits, shards) == -1);
    assert(kpu_authored_scene_v1(&f.geometry, f.rig.data(), 2u, f.steps.data(), 0u, hits, shards) == -1);
    assert(kpu_authored_scene_v1(&f.geometry, f.rig.data(), 2u, f.steps.data(), KPU_AUTHORED_STEPS + 1u, hits, shards) == -1);
    assert(kpu_authored_scene_v1(&f.geometry, f.rig.data(), 2u, f.steps.data(), 1u, nullptr, shards) == -1);
    assert(kpu_authored_scene_v1(&f.geometry, f.rig.data(), 2u, f.steps.data(), 1u, hits, nullptr) == -1);

    assert(std::memcmp(hits, expectedHits.data(), sizeof(hits)) == 0);
    assert(std::memcmp(shards, expectedShards.data(), sizeof(shards)) == 0);
}
} // namespace

int main()
{
    testValidDisjoint();
    testAdjacentNonOverlapping();
    testHitsShardsOverlap();
    testGeometryOverlapWithOutputs();
    testRigOverlapWithOutputs();
    testStepsOverlapWithOutputs();
    testBoundaryErrorCodes();
    std::puts("l159_abi_asan_tests: PASS");
    return 0;
}
