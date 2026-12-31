// 【模块职责】用断言检验自有刚体核心的接触、积分与退化输入。
// 【上游入口与下游输出】测试 main 直接调用 rigid.hpp，向本机测试控制台输出结果。
// 【线程模型与不变量】单进程夹具按固定顺序执行；不得跳过碰撞及有限性断言。
// 【安全修改指南（供人类与轻量 AI 阅读）】调整刚体算法后重编并运行 check 测试，不以编译代替执行。
#include "kpu_authored_scene_v1.h"
#include "rigid.hpp"
#include <array>
#include <bit>
#include <cassert>
#include <cstddef>
#include <cstdint>
#include <cstdio>
#include <cstring>
#include <limits>
#include <stddef.h>
#include <type_traits>
#include <vector>

extern "C"
{
#include "ultra_declarations.h"
}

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
} // namespace
static void checkBroadphase()
{
    body::Rigid room(true);
    const auto &tree = room.tree;
    int internal = 0, leaves = 0;
    std::uint64_t topology = 1469598103934665603ULL;
    auto record = [&](std::uint32_t value) {
        topology ^= static_cast<std::uint32_t>(value);
        topology *= 1099511628211ULL;
    };
    for (const auto &node : tree.nodes)
    {
        record(node.left);
        record(node.right);
        record(node.start);
        record(node.end);
        for (int axis = 0; axis < 3; ++axis)
        {
            record(std::bit_cast<std::uint32_t>(node.box.lo.axis(axis)));
            record(std::bit_cast<std::uint32_t>(node.box.hi.axis(axis)));
        }
        if (node.left >= 0)
        {
            ++internal;
        }
        else
        {
            ++leaves;
        }
    }
    for (auto index : tree.order)
    {
        record(index);
    }
    assert(tree.nodes.size() == static_cast<std::size_t>(internal + leaves));
    assert(internal + 1 == leaves && leaves > 1);
    std::printf("broadphase internal=%d leaves=%d topology=%llu\n", internal, leaves,
                static_cast<unsigned long long>(topology));
}

static std::uint64_t snapshotDigest(const std::vector<char> &snapshot)
{
    std::uint64_t digest = 1469598103934665603ULL;
    for (unsigned char byte : snapshot)
    {
        digest ^= byte;
        digest *= 1099511628211ULL;
    }
    return digest;
}

static void checkWaterNormals(const kp_world *world)
{
    constexpr int side = KP_N, cells = side * side;
    constexpr float spacing = .05f;
    std::vector<char> snapshot(kp_snapshot(world, nullptr, 0));
    kp_snapshot(world, snapshot.data(), snapshot.size());
    std::vector<float> height(cells), normal(3 * cells);
    std::memcpy(height.data(), snapshot.data() + 2 * sizeof(uint32_t), cells * sizeof(float));
    std::memcpy(normal.data(), snapshot.data() + 2 * sizeof(uint32_t) + 2 * cells * sizeof(float),
                3 * cells * sizeof(float));
    for (int z = 0; z < side; ++z)
    {
        for (int x = 0; x < side; ++x)
        {
            const int left = std::max(0, x - 1), right = std::min(side - 1, x + 1);
            const int top = std::max(0, z - 1), bottom = std::min(side - 1, z + 1);
            const float sx = (height[z * side + right] - height[z * side + left]) / ((right - left) * spacing);
            const float sz = (height[bottom * side + x] - height[top * side + x]) / ((bottom - top) * spacing);
            const float inv = 1.f / std::sqrt(1.f + sx * sx + sz * sz);
            const float *actual = normal.data() + 3 * (z * side + x);
            assert(std::abs(actual[0] + sx * inv) < 2.e-5f);
            assert(std::abs(actual[1] - inv) < 2.e-5f);
            assert(std::abs(actual[2] + sz * inv) < 2.e-5f);
        }
    }
}

static void checkConvexSweep()
{
    float cube[24], other[24], out[4];
    for (int i = 0; i < 8; ++i)
    {
        for (int j = 0; j < 3; ++j)
        {
            cube[3 * i + j] = i & (1 << j) ? .5f : -.5f;
        }
    }

    for (int k = 1; k <= 19; k++)
    {
        float delta = k * .1f;
        for (int i = 0; i < 24; ++i)
        {
            float offset = .03f;
            if (i % 3 == 0)
            {
                offset = delta;
            }
            else if (i % 3 == 1)
            {
                offset = .02f;
            }
            other[i] = cube[i] + offset;
        }

        int hit = kp_convex(cube, 8, other, 8, out);
        if (k < 10)
        {
            assert(hit == 1);
            assert(std::abs(out[3] - (1 - delta)) < 1.e-4f);
        }
        if (k > 10)
        {
            assert(hit == 0);
        }
    }
}

static void checkConvexVertexOrder(int axis, int direction, int order)
{
    std::array<float, 24> cube{}, other{};
    for (int vertex = 0; vertex < 8; ++vertex)
    {
        for (int dim = 0; dim < 3; ++dim)
        {
            cube[3 * vertex + dim] = (vertex & (1 << dim)) ? .5f : -.5f;
            const float base = ((vertex ^ order) & (1 << dim)) ? .5f : -.5f;
            other[3 * vertex + dim] = base + (dim == axis ? direction * .375f : .03125f);
        }
    }
    std::array<float, 4> result{};
    assert(kp_convex(cube.data(), 8, other.data(), 8, result.data()) == 1);
    assert(std::abs(result[3] - .625f) < 1.e-4f);
    for (int vertex = 0; vertex < 8; ++vertex)
    {
        other[3 * vertex + axis] += direction;
    }
    assert(kp_convex(cube.data(), 8, other.data(), 8, result.data()) == 0);
}

static void checkConvexOrders()
{
    for (int axis = 0; axis < 3; ++axis)
    {
        for (int order : {0, 3, 7})
        {
            checkConvexVertexOrder(axis, -1, order);
            checkConvexVertexOrder(axis, 1, order);
        }
    }
}

int main()
{
    assert(kp_step(nullptr) == 0);
    assert(kp_last_world_error() == KP_WORLD_MISSING);
    checkBroadphase();
    checkConvexSweep();
    checkConvexOrders();
    float enter;
    V n{};
    assert(body::sweep({-9, 0, 0}, {20, 0, 0}, {.1f, 1, 1}, enter, n));
    assert(n.x == -1.f && std::abs(enter - .445f) < 1.e-6f);
    assert(!body::sweep({-9, 3, 0}, {20, 0, 0}, {.1f, 1, 1}, enter, n));
    auto a = kp_create(7, 0), b = kp_create(7, 1);
    assert(a && b);
    assert(kp_last_world_error() == KP_WORLD_OK);
    checkWaterNormals(a);
    assert(!kp_splash(a, -1, 128, 1) && !kp_splash(a, 128, 128, std::numeric_limits<float>::quiet_NaN()));
    for (int i = 0; i < 300; ++i)
    {
        assert(kp_step(a) && kp_step(b));
    }
    std::vector<char> sa(kp_snapshot(a, nullptr, 0)), sb(sa.size());
    kp_snapshot(a, sa.data(), sa.size());
    kp_snapshot(b, sb.data(), sb.size());
    assert(sa == sb);
    std::printf("snapshot_300 bytes=%zu digest=%llu\n", sa.size(),
                static_cast<unsigned long long>(snapshotDigest(sa)));
    checkWaterNormals(b);
    std::vector<char> shortBuffer(sa.size() - 1, static_cast<char>(0x5a));
    const auto beforeQuery = shortBuffer;
    assert(kp_snapshot(a, shortBuffer.data(), shortBuffer.size()) == sa.size());
    assert(shortBuffer == beforeQuery);
    assert(kp_counter(a, 0) == 300 && kp_counter(a, 3) == 0);
    assert(kp_counter(a, 1) > 4000 && kp_counter(a, 2) > 1000);
    std::printf("convex, CCD, water, cold scalar vs %d-wide SIMD identical after 300 ticks\n", kp_simd(a));
    kp_destroy(a);
    kp_destroy(b);
}
