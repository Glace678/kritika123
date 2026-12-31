// 【模块职责】集中锁死 7 个跨语言 ABI 结构体编译期布局并执行 ASan/UBSan 运行时回归。
// 【上游入口与下游输出】独立包含 scene_swing_authored.hpp 与 ultra_declarations.h，向控制台输出验证结果。
// 【线程模型与不变量】单线程独立夹具；不修改外部状态，严格校验字节偏移、padding 零值与边界有限性。
// 【安全修改指南】可在 -fsanitize=address,undefined 下独立编译运行；调整任何导出结构体布局必须同步更新本测试。
#include "scene_swing_authored.hpp"
#include <array>
#include <cassert>
#include <cmath>
#include <cstddef>
#include <cstdint>
#include <cstdio>
#include <cstring>
#include <type_traits>

namespace
{
static_assert(ultra::F == KPU_AUTHORED_SHARDS);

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

static_assert(sizeof(KpuShardView) == 3176);
static_assert(alignof(KpuShardView) == 8);
static_assert(std::is_standard_layout_v<KpuShardView>);
static_assert(std::is_trivially_copyable_v<KpuShardView>);
static_assert(offsetof(KpuShardView, vertices) == 0);
static_assert(offsetof(KpuShardView, faces) == 4);
static_assert(offsetof(KpuShardView, neighbors) == 8);
static_assert(offsetof(KpuShardView, volume) == 12);
static_assert(offsetof(KpuShardView, position) == 16);
static_assert(offsetof(KpuShardView, quaternion) == 40);
static_assert(offsetof(KpuShardView, residual) == 72);
static_assert(offsetof(KpuShardView, xyz) == 104);
static_assert(offsetof(KpuShardView, tri) == 1640);

static_assert(sizeof(KpuSwingFrame) == 184);
static_assert(alignof(KpuSwingFrame) == 8);
static_assert(std::is_standard_layout_v<KpuSwingFrame>);
static_assert(std::is_trivially_copyable_v<KpuSwingFrame>);
static_assert(offsetof(KpuSwingFrame, tick) == 0);
static_assert(offsetof(KpuSwingFrame, kind) == 4);
static_assert(offsetof(KpuSwingFrame, doll) == 8);
static_assert(offsetof(KpuSwingFrame, joint) == 12);
static_assert(offsetof(KpuSwingFrame, pieces) == 16);
static_assert(offsetof(KpuSwingFrame, reserved) == 20);
static_assert(offsetof(KpuSwingFrame, fraction) == 24);
static_assert(offsetof(KpuSwingFrame, point) == 32);
static_assert(offsetof(KpuSwingFrame, impulse) == 56);
static_assert(offsetof(KpuSwingFrame, anchor) == 80);
static_assert(offsetof(KpuSwingFrame, angularImpulse) == 104);
static_assert(offsetof(KpuSwingFrame, omega) == 128);
static_assert(offsetof(KpuSwingFrame, rotation) == 152);

template <typename T>
T readAt(const std::uint8_t *base, std::size_t offset)
{
    T value{};
    std::memcpy(&value, base + offset, sizeof(T));
    return value;
}

void checkFfmByteLayout()
{
    KpuShardView shard{};
    shard.vertices = 12;
    shard.faces = 20;
    shard.neighbors = 0x55u;
    shard.volume = 0.25f;
    shard.position[2] = 3.5;
    shard.quaternion[0] = 1.0;
    shard.residual[3] = 0.125;
    shard.xyz[63][2] = -2.25;
    shard.tri[127][2] = 63u;

    std::array<std::uint8_t, sizeof(KpuShardView)> shardBytes{};
    std::memcpy(shardBytes.data(), &shard, sizeof(shard));
    assert(readAt<std::uint32_t>(shardBytes.data(), 0) == 12u);
    assert(readAt<std::uint32_t>(shardBytes.data(), 4) == 20u);
    assert(readAt<std::uint32_t>(shardBytes.data(), 8) == 0x55u);
    assert(readAt<float>(shardBytes.data(), 12) == 0.25f);
    assert(readAt<double>(shardBytes.data(), 16 + 2 * sizeof(double)) == 3.5);
    assert(readAt<double>(shardBytes.data(), 40) == 1.0);
    assert(readAt<double>(shardBytes.data(), 72 + 3 * sizeof(double)) == 0.125);
    assert(readAt<double>(shardBytes.data(), 104 + (63 * 3 + 2) * sizeof(double)) == -2.25);
    assert(readAt<std::uint32_t>(shardBytes.data(), 1640 + (127 * 3 + 2) * sizeof(std::uint32_t)) == 63u);

    KpuSwingFrame frame{};
    frame.tick = 7u;
    frame.kind = 2u;
    frame.doll = 1u;
    frame.joint = 3u;
    frame.pieces = 20u;
    frame.reserved = 0u;
    frame.fraction = 0.5;
    frame.point[1] = 1.25;
    frame.impulse[0] = -4.0;
    frame.anchor[2] = 2.0;
    frame.angularImpulse[2] = -1.5;
    frame.omega[2] = -2.625;
    frame.rotation[0] = 1.0;

    std::array<std::uint8_t, sizeof(KpuSwingFrame)> frameBytes{};
    std::memcpy(frameBytes.data(), &frame, sizeof(frame));
    assert(readAt<std::uint32_t>(frameBytes.data(), 0) == 7u);
    assert(readAt<std::uint32_t>(frameBytes.data(), 20) == 0u);
    assert(readAt<double>(frameBytes.data(), 24) == 0.5);
    assert(readAt<double>(frameBytes.data(), 32 + sizeof(double)) == 1.25);
    assert(readAt<double>(frameBytes.data(), 56) == -4.0);
    assert(readAt<double>(frameBytes.data(), 80 + 2 * sizeof(double)) == 2.0);
    assert(readAt<double>(frameBytes.data(), 104 + 2 * sizeof(double)) == -1.5);
    assert(readAt<double>(frameBytes.data(), 128 + 2 * sizeof(double)) == -2.625);
    assert(readAt<double>(frameBytes.data(), 152) == 1.0);
}

KpuAuthoredGeometry makeGeometry()
{
    KpuAuthoredGeometry geometry{};
    geometry.center[0] = 3.0;
    geometry.center[1] = 3.0;
    geometry.center[2] = 3.0;
    geometry.attitude[0] = 1.0;
    geometry.half[0] = 0.25;
    geometry.half[1] = 0.8;
    geometry.half[2] = 0.25;
    geometry.rig_origin[0] = 9.0;
    geometry.rig_origin[1] = 3.0;
    geometry.rig_origin[2] = 3.0;
    geometry.rig_attitude[0] = 1.0;
    geometry.seed = 20261219u;
    geometry.padding = 0u;
    return geometry;
}

std::array<KpuAuthoredJoint, 2> makeRig()
{
    std::array<KpuAuthoredJoint, 2> rig{};
    rig[0].parent = -1;
    rig[0].padding = 0u;
    rig[1].parent = 0;
    rig[1].padding = 0u;
    rig[1].local_point[1] = 1.0;
    rig[1].radius = 0.115;
    rig[1].inverse_inertia = 1.75;
    return rig;
}

void checkPaddingRejection()
{
    const auto baseGeometry = makeGeometry();
    const auto baseRig = makeRig();

    KpuAuthoredGeometry badGeometry = baseGeometry;
    badGeometry.padding = 1u;
    ultra::authored::Scene badGeomScene(badGeometry);
    assert(!badGeomScene.bind(badGeometry, baseRig.data(), static_cast<uint32_t>(baseRig.size())));

    auto badRig = baseRig;
    badRig[1].padding = 2u;
    ultra::authored::Scene badRigScene(baseGeometry);
    assert(!badRigScene.bind(baseGeometry, badRig.data(), static_cast<uint32_t>(badRig.size())));

    KpuAuthoredControl badControl{};
    badControl.tick = 1u;
    badControl.padding = 3u;
    badControl.from[0] = 3.0;
    badControl.from[1] = 3.0;
    badControl.from[2] = 1.5;
    badControl.to[0] = 3.0;
    badControl.to[1] = 3.0;
    badControl.to[2] = 4.5;
    badControl.impulse = 9.0;
    assert(!ultra::authored::controlsValid(&badControl, 1u));
}

void checkAuthoredRuntimeRegression()
{
    const auto geometry = makeGeometry();
    const auto rig = makeRig();
    std::array<KpuAuthoredControl, 2> steps{};
    steps[0] = {1u, 0u, {3.0, 3.0, 1.5}, {3.0, 3.0, 4.5}, 9.0};
    steps[1] = {51u, 0u, {8.0, 3.5, 3.05}, {10.0, 3.5, 3.05}, 9.0};
    assert(ultra::authored::controlsValid(steps.data(), static_cast<uint32_t>(steps.size())));

    ultra::authored::Scene scene(geometry);
    assert(scene.bind(geometry, rig.data(), static_cast<uint32_t>(rig.size())));
    ultra::Random random{geometry.seed};

    const KpuAuthoredHit propHit = scene.advance(steps[0], rig.data(), static_cast<uint32_t>(rig.size()), random);
    assert(propHit.tick == 1u && propHit.kind == 1u && propHit.shard_count == KPU_AUTHORED_SHARDS);

    const KpuAuthoredHit rigHit = scene.advance(steps[1], rig.data(), static_cast<uint32_t>(rig.size()), random);
    assert(rigHit.tick == 51u && rigHit.kind == 2u && rigHit.joint == 1u);
    assert(std::isfinite(rigHit.torque[2]) && rigHit.torque[2] < -4.0);
    assert(std::abs(rigHit.angular_delta[2] - 1.75 * rigHit.torque[2]) < 1.e-12);

    std::array<KpuAuthoredShard, KPU_AUTHORED_SHARDS> shards{};
    scene.exportShards(shards.data());
    for (const auto &shard : shards)
    {
        assert(shard.vertices >= 4u && shard.vertices <= 64u);
        assert(shard.triangles >= 4u && shard.triangles <= 128u);
        for (uint32_t v = 0; v < shard.vertices; ++v)
        {
            assert(std::isfinite(shard.xyz[v][0]) && std::isfinite(shard.xyz[v][1]) && std::isfinite(shard.xyz[v][2]));
        }
        for (uint32_t t = 0; t < shard.triangles; ++t)
        {
            assert(shard.faces[t][0] < shard.vertices && shard.faces[t][1] < shard.vertices &&
                   shard.faces[t][2] < shard.vertices);
        }
    }
}
} // namespace

int main()
{
    checkFfmByteLayout();
    checkPaddingRejection();
    checkAuthoredRuntimeRegression();
    std::printf("l159_abi_asan_tests: 7/7 ABI struct static_asserts and ASan/UBSan runtime checks passed\n");
    return 0;
}
