// 【模块职责】验证 Shard::compile 重入幂等性与 Fracture::split 失败复位和参数校验。
// 【上游入口与下游输出】直接包含 fracture.hpp 并以 ASan/UBSan 独立编译运行，输出验证摘要。
// 【线程模型与不变量】单进程串行执行；确保无未初始化内存读取、无脏状态残留且与正常基线一致。
// 【安全修改指南（供人类与轻量 AI 阅读）】变更 FractureBox 校验或 Shard::compile 逻辑后复跑本测试。
#include "fracture.hpp"
#include <cmath>
#include <cstring>
#include <iostream>
#include <limits>
#include <stdexcept>
#include <string>

namespace
{
void require(bool ok, const char *reason)
{
    if (!ok)
    {
        throw std::runtime_error(reason);
    }
}

bool sameVec(V a, V b)
{
    return a.x == b.x && a.y == b.y && a.z == b.z;
}

void assertShardEqual(const ultra::Shard &lhs, const ultra::Shard &rhs)
{
    require(lhs.n == rhs.n, "shard vertex count mismatch");
    require(lhs.t == rhs.t, "shard triangle count mismatch");
    require(lhs.volume == rhs.volume, "shard volume mismatch");
    require(lhs.bound == rhs.bound, "shard bound mismatch");
    require(lhs.neighbors == rhs.neighbors, "shard neighbors mismatch");
    require(sameVec(lhs.rest, rhs.rest), "shard rest mismatch");
    for (int i = 0; i < lhs.n; ++i)
    {
        require(sameVec(lhs.verts[i], rhs.verts[i]), "shard vertex mismatch");
    }
    for (int i = 0; i < lhs.t; ++i)
    {
        const bool sameTri = lhs.triangles[i][0] == rhs.triangles[i][0] &&
                             lhs.triangles[i][1] == rhs.triangles[i][1] &&
                             lhs.triangles[i][2] == rhs.triangles[i][2];
        require(sameTri, "shard triangle mismatch");
    }
}

void assertFractureClean(const ultra::Fracture &fracture)
{
    require(!fracture.broken, "broken flag must be false after reset");
    require(fracture.total == 0.0f, "total must be zero after reset");
    require(fracture.bonds == 0, "bonds must be zero after reset");
    for (double entry : fracture.residual)
    {
        require(entry == 0.0, "residual must be zero after reset");
    }
    for (const auto &piece : fracture.pieces)
    {
        require(piece.n == 0 && piece.t == 0, "piece counts must be zero after reset");
        require(piece.volume == 0.0f && piece.bound == 0.0f, "piece metrics must be zero after reset");
        require(piece.neighbors == 0u, "piece neighbors must be zero after reset");
    }
}

void assertFractureEqual(const ultra::Fracture &lhs, const ultra::Fracture &rhs)
{
    require(lhs.broken == rhs.broken, "broken mismatch");
    require(lhs.total == rhs.total, "total volume mismatch");
    require(lhs.bonds == rhs.bonds, "bonds mismatch");
    for (int i = 0; i < 4; ++i)
    {
        require(lhs.residual[i] == rhs.residual[i], "residual mismatch");
    }
    for (int i = 0; i < ultra::F; ++i)
    {
        assertShardEqual(lhs.pieces[i], rhs.pieces[i]);
    }
}

void testShardCompileIdempotent()
{
    ultra::Poly cell{};
    cell.init({0.48, 0.48, 0.48});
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

void expectInvalidBounds(const ultra::FractureBox &badBox, const char *label)
{
    ultra::Fracture fracture{};
    ultra::Random rng{42u};
    bool threwExpected = false;
    try
    {
        fracture.split(rng, badBox);
    }
    catch (const char *msg)
    {
        threwExpected = std::strcmp(msg, "invalid fracture bounds") == 0;
    }
    require(threwExpected, label);
    assertFractureClean(fracture);
}

void testInvalidFractureBounds()
{
    const double nan = std::numeric_limits<double>::quiet_NaN();
    const double inf = std::numeric_limits<double>::infinity();
    expectInvalidBounds({{0.0, 0.0, 0.0}, {0.0, 0.0, 0.0}}, "zero bounds not rejected");
    expectInvalidBounds({{-0.48, 0.48, 0.48}, {0.46, 0.46, 0.46}}, "negative half not rejected");
    expectInvalidBounds({{0.48, 0.48, 0.48}, {0.46, 0.0, 0.46}}, "zero inner not rejected");
    expectInvalidBounds({{0.48, 0.48, 0.48}, {0.50, 0.46, 0.46}}, "inner > half not rejected");
    expectInvalidBounds({{nan, 0.48, 0.48}, {0.46, 0.46, 0.46}}, "NaN half not rejected");
    expectInvalidBounds({{0.48, 0.48, 0.48}, {0.46, inf, 0.46}}, "Inf inner not rejected");
    expectInvalidBounds({{1e200, 1e200, 1e200}, {1e199, 1e199, 1e199}}, "overflow volume not rejected");
}

void testFractureSplitRecoveryAfterFailure()
{
    const uint32_t seed = 20261230u;
    ultra::Fracture baseline{};
    ultra::Random baseRng{seed};
    baseline.split(baseRng, ultra::FractureBox{});
    require(baseline.broken, "baseline split must set broken");

    ultra::Fracture recovered{};
    ultra::Random badRng{99u};
    bool threwInvalid = false;
    try
    {
        recovered.split(badRng, ultra::FractureBox{{0.0, 0.0, 0.0}, {0.0, 0.0, 0.0}});
    }
    catch (const char *msg)
    {
        threwInvalid = std::strcmp(msg, "invalid fracture bounds") == 0;
    }
    require(threwInvalid, "expected invalid fracture bounds exception");
    assertFractureClean(recovered);

    bool threwMidSplit = false;
    try
    {
        const ultra::FractureBox tinyBox{{1e-5, 1e-5, 1e-5}, {9e-6, 9e-6, 9e-6}};
        recovered.split(badRng, tinyBox);
    }
    catch (const char *)
    {
        threwMidSplit = true;
    }
    require(threwMidSplit, "expected mid-split exception on tiny box");
    assertFractureClean(recovered);

    ultra::Random retryRng{seed};
    recovered.split(retryRng, ultra::FractureBox{});
    require(recovered.broken, "recovered split must succeed");
    assertFractureEqual(baseline, recovered);
}

void testActiveFractureReuseRejected()
{
    ultra::Fracture fracture{};
    ultra::Random rng{20261230u};
    fracture.split(rng, ultra::FractureBox{});
    const ultra::Fracture snapshot = fracture;

    bool threwReuse = false;
    try
    {
        fracture.split(rng, ultra::FractureBox{});
    }
    catch (const char *msg)
    {
        threwReuse = std::strcmp(msg, "cannot reuse an active fracture") == 0;
    }
    require(threwReuse, "active fracture reuse must throw");
    assertFractureEqual(snapshot, fracture);
}
} // namespace

int main()
{
    testShardCompileIdempotent();
    testInvalidFractureBounds();
    testFractureSplitRecoveryAfterFailure();
    testActiveFractureReuseRejected();
    std::cout << "l159_abi_asan_tests: OK\n";
    return 0;
}
