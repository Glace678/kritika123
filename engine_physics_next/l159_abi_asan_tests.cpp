// 【模块职责】收敛全量 L159 跨语言 ABI 静态断言与 ASan/UBSan 回归用例（含纯头文件模式与完整联编模式）。
// 【上游入口与下游输出】校验 7 个导出结构体布局、fracture 守卫与重入复位，并在完整模式下验证 kpu_authored_scene_v1。
// 【线程模型与不变量】单线程本地栈/堆夹具；失败路径严禁改写输入或输出缓冲区，禁止未初始化读取与移位 UB。
// 【安全修改指南】纯头文件门禁用 -DL159_HEADER_ONLY_ABI_CHECK；完整模式联编 kpu_authored_scene_v1.cpp，须以 ASan/UBSan 复跑。
#include "fracture.hpp"
#include "kpu_authored_scene_v1.h"
#include "ultra.h"
#ifndef L159_HEADER_ONLY_ABI_CHECK
#include "scene_swing_authored.hpp"
#endif

#include <array>
#include <cassert>
#include <cmath>
#include <cstddef>
#include <cstdint>
#include <cstdio>
#include <cstring>
#include <limits>
#include <stdexcept>
#include <type_traits>
#include <vector>

namespace {
template <typename T, std::size_t Size, std::size_t Align>
constexpr bool kAbiLayoutOk = sizeof(T) == Size && alignof(T) == Align &&
    std::is_standard_layout_v<T> && std::is_trivially_copyable_v<T>;

static_assert(ultra::F == KPU_AUTHORED_SHARDS);

static_assert(kAbiLayoutOk<KpuAuthoredGeometry, 144, 8>);
static_assert(offsetof(KpuAuthoredGeometry, center) == 0 && offsetof(KpuAuthoredGeometry, attitude) == 24 &&
              offsetof(KpuAuthoredGeometry, half) == 56 && offsetof(KpuAuthoredGeometry, rig_origin) == 80 &&
              offsetof(KpuAuthoredGeometry, rig_attitude) == 104 && offsetof(KpuAuthoredGeometry, seed) == 136 &&
              offsetof(KpuAuthoredGeometry, padding) == 140);

static_assert(kAbiLayoutOk<KpuAuthoredJoint, 48, 8>);
static_assert(offsetof(KpuAuthoredJoint, parent) == 0 && offsetof(KpuAuthoredJoint, padding) == 4 &&
              offsetof(KpuAuthoredJoint, local_point) == 8 && offsetof(KpuAuthoredJoint, radius) == 32 &&
              offsetof(KpuAuthoredJoint, inverse_inertia) == 40);

static_assert(kAbiLayoutOk<KpuAuthoredControl, 64, 8>);
static_assert(offsetof(KpuAuthoredControl, tick) == 0 && offsetof(KpuAuthoredControl, padding) == 4 &&
              offsetof(KpuAuthoredControl, from) == 8 && offsetof(KpuAuthoredControl, to) == 32 &&
              offsetof(KpuAuthoredControl, impulse) == 56);

static_assert(kAbiLayoutOk<KpuAuthoredHit, 144, 8>);
static_assert(offsetof(KpuAuthoredHit, tick) == 0 && offsetof(KpuAuthoredHit, kind) == 4 &&
              offsetof(KpuAuthoredHit, joint) == 8 && offsetof(KpuAuthoredHit, shard_count) == 12 &&
              offsetof(KpuAuthoredHit, fraction) == 16 && offsetof(KpuAuthoredHit, point) == 24 &&
              offsetof(KpuAuthoredHit, impulse) == 48 && offsetof(KpuAuthoredHit, anchor) == 72 &&
              offsetof(KpuAuthoredHit, torque) == 96 && offsetof(KpuAuthoredHit, angular_delta) == 120);

static_assert(kAbiLayoutOk<KpuAuthoredShard, 1928, 8>);
static_assert(offsetof(KpuAuthoredShard, vertices) == 0 && offsetof(KpuAuthoredShard, triangles) == 4 &&
              offsetof(KpuAuthoredShard, xyz) == 8 && offsetof(KpuAuthoredShard, faces) == 1544);

static_assert(kAbiLayoutOk<KpuShardView, 3176, 8>);
static_assert(offsetof(KpuShardView, vertices) == 0 && offsetof(KpuShardView, faces) == 4 &&
              offsetof(KpuShardView, neighbors) == 8 && offsetof(KpuShardView, volume) == 12 &&
              offsetof(KpuShardView, position) == 16 && offsetof(KpuShardView, quaternion) == 40 &&
              offsetof(KpuShardView, residual) == 72 && offsetof(KpuShardView, xyz) == 104 &&
              offsetof(KpuShardView, tri) == 1640);

static_assert(kAbiLayoutOk<KpuSwingFrame, 184, 8>);
static_assert(offsetof(KpuSwingFrame, tick) == 0 && offsetof(KpuSwingFrame, kind) == 4 &&
              offsetof(KpuSwingFrame, doll) == 8 && offsetof(KpuSwingFrame, joint) == 12 &&
              offsetof(KpuSwingFrame, pieces) == 16 && offsetof(KpuSwingFrame, reserved) == 20 &&
              offsetof(KpuSwingFrame, fraction) == 24 && offsetof(KpuSwingFrame, point) == 32 &&
              offsetof(KpuSwingFrame, impulse) == 56 && offsetof(KpuSwingFrame, anchor) == 80 &&
              offsetof(KpuSwingFrame, angularImpulse) == 104 && offsetof(KpuSwingFrame, omega) == 128 &&
              offsetof(KpuSwingFrame, rotation) == 152);

void require(bool ok, const char *reason) {
    if (!ok) { throw std::runtime_error(reason); }
}

template <typename T>
T readAt(const std::uint8_t *base, std::size_t offset) {
    T value{};
    std::memcpy(&value, base + offset, sizeof(T));
    return value;
}

template <class Fn>
void expectThrow(Fn &&fn, const char *expected, const char *label) {
    try { fn(); }
    catch (const char *reason) {
        if (std::strcmp(reason, expected) != 0) {
            std::fprintf(stderr, "[FAIL] %s: expected \"%s\", got \"%s\"\n", label, expected, reason);
            throw std::runtime_error(label);
        }
        return;
    }
    std::fprintf(stderr, "[FAIL] %s: expected exception \"%s\" was not thrown\n", label, expected);
    throw std::runtime_error(label);
}

void checkFfmByteLayout() {
    KpuShardView shard{};
    shard.vertices = 12u; shard.faces = 20u; shard.neighbors = 0x55u; shard.volume = 0.25f;
    shard.position[2] = 3.5; shard.quaternion[0] = 1.0; shard.residual[3] = 0.125;
    shard.xyz[63][2] = -2.25; shard.tri[127][2] = 63u;

    std::array<std::uint8_t, sizeof(KpuShardView)> sb{};
    std::memcpy(sb.data(), &shard, sizeof(shard));
    assert(readAt<std::uint32_t>(sb.data(), 0) == 12u && readAt<std::uint32_t>(sb.data(), 4) == 20u);
    assert(readAt<std::uint32_t>(sb.data(), 8) == 0x55u && readAt<float>(sb.data(), 12) == 0.25f);
    assert(readAt<double>(sb.data(), 16 + 2 * sizeof(double)) == 3.5 && readAt<double>(sb.data(), 40) == 1.0);
    assert(readAt<double>(sb.data(), 72 + 3 * sizeof(double)) == 0.125);
    assert(readAt<double>(sb.data(), 104 + (63 * 3 + 2) * sizeof(double)) == -2.25);
    assert(readAt<std::uint32_t>(sb.data(), 1640 + (127 * 3 + 2) * sizeof(std::uint32_t)) == 63u);

    KpuSwingFrame frame{};
    frame.tick = 7u; frame.kind = 2u; frame.doll = 1u; frame.joint = 3u; frame.pieces = 20u;
    frame.reserved = 0u; frame.fraction = 0.5; frame.point[1] = 1.25; frame.impulse[0] = -4.0;
    frame.anchor[2] = 2.0; frame.angularImpulse[2] = -1.5; frame.omega[2] = -2.625; frame.rotation[0] = 1.0;

    std::array<std::uint8_t, sizeof(KpuSwingFrame)> fb{};
    std::memcpy(fb.data(), &frame, sizeof(frame));
    assert(readAt<std::uint32_t>(fb.data(), 0) == 7u && readAt<std::uint32_t>(fb.data(), 20) == 0u);
    assert(readAt<double>(fb.data(), 24) == 0.5 && readAt<double>(fb.data(), 32 + sizeof(double)) == 1.25);
    assert(readAt<double>(fb.data(), 56) == -4.0 && readAt<double>(fb.data(), 80 + 2 * sizeof(double)) == 2.0);
    assert(readAt<double>(fb.data(), 104 + 2 * sizeof(double)) == -1.5);
    assert(readAt<double>(fb.data(), 128 + 2 * sizeof(double)) == -2.625 && readAt<double>(fb.data(), 152) == 1.0);
}

ultra::Poly makeValidBox() {
    ultra::Poly poly{};
    poly.init({0.48, 0.48, 0.48});
    return poly;
}

void testFaceAndPolyBounds() {
    for (const int badSize : {0, 2, 33}) {
        ultra::Face face{};
        face.size = badSize;
        expectThrow([&] { face.orient({0, 0, 1}); }, "invalid face size", "Face::orient bad size");
    }
    for (const int badSize : {0, 33}) {
        ultra::Poly poly{};
        poly.n = 1;
        poly.faces[0].size = badSize;
        expectThrow([&] { poly.cut({1, 0, 0}, 0.0, 0); }, "invalid face size", "Poly::cut bad face size");
        expectThrow([&] { (void)poly.centroid({0, 0, 0}); }, "invalid face size", "Poly::centroid bad face size");
    }
    for (const int badCount : {-1, 29}) {
        ultra::Poly poly{};
        poly.n = badCount;
        expectThrow([&] { poly.cut({1, 0, 0}, 0.0, 0); }, "invalid poly face count", "Poly::cut bad n");
        expectThrow([&] { (void)poly.centroid({0, 0, 0}); }, "invalid poly face count", "Poly::centroid bad n");
    }
}

void testShardCompilePeerAndBounds() {
    for (const int badPeer : {32, ultra::F}) {
        ultra::Poly poly = makeValidBox();
        poly.faces[0].peer = badPeer;
        ultra::Shard shard{};
        expectThrow([&] { shard.compile(poly, {0, 0, 0}); }, "invalid peer index", "Shard::compile bad peer");
    }
    for (const int badSize : {0, 33}) {
        ultra::Poly poly = makeValidBox();
        poly.faces[0].size = badSize;
        ultra::Shard shard{};
        expectThrow([&] { shard.compile(poly, {0, 0, 0}); }, "invalid face size", "Shard::compile bad face size");
    }
    for (const int badCount : {-1, 29}) {
        ultra::Poly poly{};
        poly.n = badCount;
        ultra::Shard shard{};
        expectThrow([&] { shard.compile(poly, {0, 0, 0}); }, "invalid poly face count", "Shard::compile bad n");
    }
}

void testFractureBuildSeedsAndBounds() {
    std::array<ultra::Site, ultra::F> seeds{};
    for (int i = 0; i < ultra::F; ++i) { seeds[i] = {0.02 * i - 0.2, 0.01 * i - 0.1, 0.015 * i - 0.15}; }
    const ultra::Site validHalf{0.48, 0.48, 0.48};
    ultra::Poly cell{};

    expectThrow([&] { ultra::Fracture::build(cell, nullptr, 0, validHalf); }, "invalid fracture seed", "seeds=nullptr");
    expectThrow([&] { ultra::Fracture::build(cell, seeds.data(), -1, validHalf); }, "invalid fracture seed", "owner=-1");
    expectThrow([&] { ultra::Fracture::build(cell, seeds.data(), ultra::F, validHalf); }, "invalid fracture seed", "owner=F");

    const double nanVal = std::numeric_limits<double>::quiet_NaN();
    const double infVal = std::numeric_limits<double>::infinity();
    const ultra::Site badHalves[] = {
        {0.0, 0.48, 0.48}, {0.48, -0.1, 0.48}, {0.48, 0.48, nanVal}, {infVal, 0.48, 0.48}};
    for (const ultra::Site &half : badHalves) {
        expectThrow([&] { ultra::Fracture::build(cell, seeds.data(), 0, half); }, "invalid fracture bounds", "bad half");
    }

    ultra::Random rng{20261219u};
    ultra::Fracture fracture{};
    fracture.split(rng);
    require(fracture.broken && fracture.bonds > 0, "valid fracture split failed");
}

bool sameVec(V a, V b) { return a.x == b.x && a.y == b.y && a.z == b.z; }

void assertShardEqual(const ultra::Shard &lhs, const ultra::Shard &rhs) {
    require(lhs.n == rhs.n && lhs.t == rhs.t && lhs.volume == rhs.volume &&
            lhs.bound == rhs.bound && lhs.neighbors == rhs.neighbors && sameVec(lhs.rest, rhs.rest),
            "shard header mismatch");
    for (int i = 0; i < lhs.n; ++i) { require(sameVec(lhs.verts[i], rhs.verts[i]), "shard vertex mismatch"); }
    for (int i = 0; i < lhs.t; ++i) {
        require(lhs.triangles[i][0] == rhs.triangles[i][0] && lhs.triangles[i][1] == rhs.triangles[i][1] &&
                lhs.triangles[i][2] == rhs.triangles[i][2], "shard triangle mismatch");
    }
}

void assertFractureClean(const ultra::Fracture &fracture) {
    require(!fracture.broken && fracture.total == 0.0f && fracture.bonds == 0, "fracture header not reset");
    for (double entry : fracture.residual) { require(entry == 0.0, "residual not reset"); }
    for (const auto &p : fracture.pieces) {
        require(p.n == 0 && p.t == 0 && p.volume == 0.0f && p.bound == 0.0f && p.neighbors == 0u, "piece not reset");
    }
}

void assertFractureEqual(const ultra::Fracture &lhs, const ultra::Fracture &rhs) {
    require(lhs.broken == rhs.broken && lhs.total == rhs.total && lhs.bonds == rhs.bonds, "fracture summary mismatch");
    for (int i = 0; i < 4; ++i) { require(lhs.residual[i] == rhs.residual[i], "residual mismatch"); }
    for (int i = 0; i < ultra::F; ++i) { assertShardEqual(lhs.pieces[i], rhs.pieces[i]); }
}

void testShardCompileIdempotent() {
    ultra::Poly cell = makeValidBox();
    cell.cut({1.0, 0.25, -0.15}, 0.12, 3);
    const ultra::Site center = cell.centroid({0.0, 0.0, 0.0});

    ultra::Shard first{};
    first.compile(cell, center);
    require(first.n >= 4 && first.t == 2 * first.n - 4, "initial shard topology invalid");
    require(first.volume > 0.0f && first.neighbors == (1u << 3), "initial shard volume or peer invalid");

    ultra::Shard repeated = first;
    repeated.compile(cell, center);
    assertShardEqual(first, repeated);
    repeated.neighbors = 0xdeadbeefu;
    repeated.bound = 999.0f;
    repeated.volume = 123.0f;
    repeated.compile(cell, center);
    assertShardEqual(first, repeated);
}

void testInvalidFractureBounds() {
    const double nan = std::numeric_limits<double>::quiet_NaN();
    const double inf = std::numeric_limits<double>::infinity();
    const ultra::FractureBox badBoxes[] = {
        {{0.0, 0.0, 0.0}, {0.0, 0.0, 0.0}}, {{-0.48, 0.48, 0.48}, {0.46, 0.46, 0.46}},
        {{0.48, 0.48, 0.48}, {0.46, 0.0, 0.46}}, {{0.48, 0.48, 0.48}, {0.50, 0.46, 0.46}},
        {{nan, 0.48, 0.48}, {0.46, 0.46, 0.46}}, {{0.48, 0.48, 0.48}, {0.46, inf, 0.46}},
        {{1e200, 1e200, 1e200}, {1e199, 1e199, 1e199}}};
    for (const auto &badBox : badBoxes) {
        ultra::Fracture fracture{};
        ultra::Random rng{42u};
        expectThrow([&] { fracture.split(rng, badBox); }, "invalid fracture bounds", "bad FractureBox");
        assertFractureClean(fracture);
    }
}

void testFractureRecoveryAndReuse() {
    const std::uint32_t seed = 20261230u;
    ultra::Fracture baseline{}, recovered{};
    ultra::Random baseRng{seed}, badRng{99u}, retryRng{seed};
    baseline.split(baseRng, ultra::FractureBox{});
    require(baseline.broken, "baseline split must set broken");

    expectThrow([&] { recovered.split(badRng, ultra::FractureBox{{0.0, 0.0, 0.0}, {0.0, 0.0, 0.0}}); },
                "invalid fracture bounds", "recovered invalid bounds");
    assertFractureClean(recovered);

    bool threwMidSplit = false;
    try { recovered.split(badRng, ultra::FractureBox{{1e-5, 1e-5, 1e-5}, {9e-6, 9e-6, 9e-6}}); }
    catch (const char *) { threwMidSplit = true; }
    require(threwMidSplit, "expected mid-split exception on tiny box");
    assertFractureClean(recovered);

    recovered.split(retryRng, ultra::FractureBox{});
    require(recovered.broken, "recovered split must succeed");
    assertFractureEqual(baseline, recovered);

    const ultra::Fracture snapshot = recovered;
    expectThrow([&] { recovered.split(retryRng, ultra::FractureBox{}); },
                "cannot reuse an active fracture", "active fracture reuse");
    assertFractureEqual(snapshot, recovered);
}

#ifndef L159_HEADER_ONLY_ABI_CHECK
constexpr std::size_t kShardBufBytes = std::size_t(KPU_AUTHORED_SHARDS) * sizeof(KpuAuthoredShard);
constexpr unsigned char kHitSentinel = 0x43, kShardSentinel = 0x58, kRawSentinel = 0xA5;

struct SceneFixture {
    KpuAuthoredGeometry geometry{};
    std::array<KpuAuthoredJoint, 2> rig{};
    std::array<KpuAuthoredControl, 2> steps{};
};

SceneFixture makeValidFixture() {
    SceneFixture f{};
    f.geometry = {{3.0, 3.0, 3.0}, {1.0, 0.0, 0.0, 0.0}, {0.25, 0.8, 0.25},
                  {9.0, 3.0, 3.0}, {1.0, 0.0, 0.0, 0.0}, 20261219u, 0u};
    f.rig[0] = {-1, 0u, {0.0, 0.0, 0.0}, 0.0, 0.0};
    f.rig[1] = {0, 0u, {0.0, 1.0, 0.0}, 0.115, 1.75};
    f.steps[0] = {1u, 0u, {3.0, 3.0, 1.5}, {3.0, 3.0, 4.5}, 9.0};
    f.steps[1] = {51u, 0u, {8.0, 3.5, 3.05}, {10.0, 3.5, 3.05}, 9.0};
    return f;
}

std::size_t alignUp(std::size_t value, std::size_t alignment) { return (value + alignment - 1u) & ~(alignment - 1u); }

void testValidAndAdjacentDisjoint() {
    const SceneFixture f = makeValidFixture();
    KpuAuthoredHit hits[2]{};
    KpuAuthoredShard shards[KPU_AUTHORED_SHARDS]{};
    std::memset(hits, kHitSentinel, sizeof(hits));
    std::memset(shards, kShardSentinel, sizeof(shards));
    assert(kpu_authored_scene_v1(&f.geometry, f.rig.data(), 2u, f.steps.data(), 1u, hits, shards) == 0);
    assert(hits[0].kind == 1u && hits[0].shard_count == KPU_AUTHORED_SHARDS && shards[0].vertices == 12u);

    const std::size_t shardOffset = alignUp(sizeof(KpuAuthoredHit), alignof(KpuAuthoredShard));
    alignas(std::max_align_t) std::array<unsigned char, sizeof(KpuAuthoredHit) + 64u + kShardBufBytes> storage{};
    storage.fill(kRawSentinel);
    auto *adjHits = reinterpret_cast<KpuAuthoredHit *>(storage.data());
    auto *adjShards = reinterpret_cast<KpuAuthoredShard *>(storage.data() + shardOffset);
    assert(kpu_authored_scene_v1(&f.geometry, f.rig.data(), 2u, f.steps.data(), 1u, adjHits, adjShards) == 0);
    assert(adjHits[0].kind == 1u && adjShards[0].vertices == 12u);
}

void testAllBufferOverlapGuards() {
    const SceneFixture f = makeValidFixture();
    std::vector<unsigned char> raw(kShardBufBytes + 2u * sizeof(KpuAuthoredHit), kRawSentinel);
    const std::vector<unsigned char> expected = raw;
    auto *shards = reinterpret_cast<KpuAuthoredShard *>(raw.data());
    auto *hitsFull = reinterpret_cast<KpuAuthoredHit *>(raw.data());
    assert(kpu_authored_scene_v1(&f.geometry, f.rig.data(), 2u, f.steps.data(), 1u, hitsFull, shards) == -1);
    assert(raw == expected);

    const std::size_t partialOff = alignUp(sizeof(KpuAuthoredShard), alignof(KpuAuthoredHit));
    auto *hitsPart = reinterpret_cast<KpuAuthoredHit *>(raw.data() + partialOff);
    assert(kpu_authored_scene_v1(&f.geometry, f.rig.data(), 2u, f.steps.data(), 2u, hitsPart, shards) == -1);
    assert(raw == expected);

    auto checkInputAlias = [&](const void *src, std::size_t bytes, auto invoke) {
        std::vector<unsigned char> buf(kShardBufBytes + bytes, kRawSentinel);
        std::memcpy(buf.data(), src, bytes);
        const std::vector<unsigned char> expBuf = buf;
        KpuAuthoredHit h[1]{};
        KpuAuthoredShard s[KPU_AUTHORED_SHARDS]{};
        std::memset(h, kHitSentinel, sizeof(h));
        std::memset(s, kShardSentinel, sizeof(s));
        std::vector<unsigned char> expH(sizeof(h), kHitSentinel), expS(sizeof(s), kShardSentinel);
        assert(invoke(buf.data(), reinterpret_cast<KpuAuthoredHit *>(buf.data()), s) == -1);
        assert(buf == expBuf && std::memcmp(s, expS.data(), sizeof(s)) == 0);
        assert(invoke(buf.data(), h, reinterpret_cast<KpuAuthoredShard *>(buf.data())) == -1);
        assert(buf == expBuf && std::memcmp(h, expH.data(), sizeof(h)) == 0);
    };
    checkInputAlias(&f.geometry, sizeof(f.geometry), [&](void *p, KpuAuthoredHit *h, KpuAuthoredShard *s) {
        return kpu_authored_scene_v1(static_cast<const KpuAuthoredGeometry *>(p), f.rig.data(), 2u, f.steps.data(), 1u, h, s);
    });
    checkInputAlias(f.rig.data(), sizeof(f.rig), [&](void *p, KpuAuthoredHit *h, KpuAuthoredShard *s) {
        return kpu_authored_scene_v1(&f.geometry, static_cast<const KpuAuthoredJoint *>(p), 2u, f.steps.data(), 1u, h, s);
    });
    checkInputAlias(f.steps.data(), sizeof(f.steps), [&](void *p, KpuAuthoredHit *h, KpuAuthoredShard *s) {
        return kpu_authored_scene_v1(&f.geometry, f.rig.data(), 2u, static_cast<const KpuAuthoredControl *>(p), 1u, h, s);
    });
}

void testBoundaryAndPaddingErrors() {
    const SceneFixture f = makeValidFixture();
    KpuAuthoredHit hits[1]{};
    KpuAuthoredShard shards[KPU_AUTHORED_SHARDS]{};
    std::memset(hits, kHitSentinel, sizeof(hits));
    std::memset(shards, kShardSentinel, sizeof(shards));
    std::vector<unsigned char> expH(sizeof(hits), kHitSentinel), expS(sizeof(shards), kShardSentinel);

    assert(kpu_authored_scene_v1(nullptr, f.rig.data(), 2u, f.steps.data(), 1u, hits, shards) == -1);
    assert(kpu_authored_scene_v1(&f.geometry, f.rig.data(), 0u, f.steps.data(), 1u, hits, shards) == -1);
    assert(kpu_authored_scene_v1(&f.geometry, f.rig.data(), KPU_AUTHORED_JOINTS + 1u, f.steps.data(), 1u, hits, shards) == -1);
    assert(kpu_authored_scene_v1(&f.geometry, f.rig.data(), 2u, f.steps.data(), 0u, hits, shards) == -1);
    assert(kpu_authored_scene_v1(&f.geometry, f.rig.data(), 2u, f.steps.data(), KPU_AUTHORED_STEPS + 1u, hits, shards) == -1);
    assert(kpu_authored_scene_v1(&f.geometry, f.rig.data(), 2u, f.steps.data(), 1u, nullptr, shards) == -1);
    assert(kpu_authored_scene_v1(&f.geometry, f.rig.data(), 2u, f.steps.data(), 1u, hits, nullptr) == -1);

    SceneFixture badGeom = f, badRig = f, badCtrl = f;
    badGeom.geometry.padding = 1u;
    badRig.rig[1].padding = 2u;
    badCtrl.steps[0].padding = 3u;
    assert(!ultra::authored::Scene(badGeom.geometry).bind(badGeom.geometry, f.rig.data(), 2u));
    assert(kpu_authored_scene_v1(&badGeom.geometry, f.rig.data(), 2u, f.steps.data(), 1u, hits, shards) == -1);
    assert(!ultra::authored::Scene(f.geometry).bind(f.geometry, badRig.rig.data(), 2u));
    assert(kpu_authored_scene_v1(&f.geometry, badRig.rig.data(), 2u, f.steps.data(), 1u, hits, shards) == -1);
    assert(!ultra::authored::controlsValid(badCtrl.steps.data(), 1u));
    assert(kpu_authored_scene_v1(&f.geometry, f.rig.data(), 2u, badCtrl.steps.data(), 1u, hits, shards) == -1);
    assert(std::memcmp(hits, expH.data(), sizeof(hits)) == 0 && std::memcmp(shards, expS.data(), sizeof(shards)) == 0);
}

void testAuthoredRuntimeRegression() {
    const SceneFixture f = makeValidFixture();
    assert(ultra::authored::controlsValid(f.steps.data(), static_cast<uint32_t>(f.steps.size())));
    ultra::authored::Scene scene(f.geometry);
    assert(scene.bind(f.geometry, f.rig.data(), static_cast<uint32_t>(f.rig.size())));
    ultra::Random random{f.geometry.seed};

    const KpuAuthoredHit propHit = scene.advance(f.steps[0], f.rig.data(), 2u, random);
    assert(propHit.tick == 1u && propHit.kind == 1u && propHit.shard_count == KPU_AUTHORED_SHARDS);
    const KpuAuthoredHit rigHit = scene.advance(f.steps[1], f.rig.data(), 2u, random);
    assert(rigHit.tick == 51u && rigHit.kind == 2u && rigHit.joint == 1u);
    assert(std::isfinite(rigHit.torque[2]) && rigHit.torque[2] < -4.0);
    assert(std::abs(rigHit.angular_delta[2] - 1.75 * rigHit.torque[2]) < 1.e-12);

    std::array<KpuAuthoredShard, KPU_AUTHORED_SHARDS> shards{};
    scene.exportShards(shards.data());
    for (const auto &shard : shards) {
        assert(shard.vertices >= 4u && shard.vertices <= 64u && shard.triangles >= 4u && shard.triangles <= 128u);
        for (uint32_t v = 0; v < shard.vertices; ++v) {
            assert(std::isfinite(shard.xyz[v][0]) && std::isfinite(shard.xyz[v][1]) && std::isfinite(shard.xyz[v][2]));
        }
        for (uint32_t t = 0; t < shard.triangles; ++t) {
            assert(shard.faces[t][0] < shard.vertices && shard.faces[t][1] < shard.vertices && shard.faces[t][2] < shard.vertices);
        }
    }
}
#endif
} // namespace

int main() {
    checkFfmByteLayout();
    testFaceAndPolyBounds();
    testShardCompilePeerAndBounds();
    testFractureBuildSeedsAndBounds();
    testShardCompileIdempotent();
    testInvalidFractureBounds();
    testFractureRecoveryAndReuse();
#ifndef L159_HEADER_ONLY_ABI_CHECK
    testValidAndAdjacentDisjoint();
    testAllBufferOverlapGuards();
    testBoundaryAndPaddingErrors();
    testAuthoredRuntimeRegression();
    std::puts("l159_abi_asan_tests: FULL PASS (7/7 ABI static_asserts + fracture + authored scene)");
#else
    std::puts("l159_abi_asan_tests: HEADER-ONLY PASS (7/7 ABI static_asserts + FFM + fracture)");
#endif
    return 0;
}
