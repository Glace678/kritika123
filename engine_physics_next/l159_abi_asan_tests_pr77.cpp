// 【模块职责】固化 fracture.hpp 空面、peer 移位与 owner/seeds/half 边界守卫的 ASan/UBSan 负向回归测试。
// 【上游入口与下游输出】独立编译运行于 ASan+UBSan 环境，验证异常抛出且零内存越界与未定义行为。
// 【线程模型与不变量】单进程串行；每项非法输入必须稳定抛出 const char* 异常，不触发越界读写或移位 UB。
// 【安全修改指南（供人类与轻量 AI 阅读）】调整 fracture.hpp 前置守卫后使用 -fsanitize=address,undefined 复跑本文件。
#include "fracture.hpp"
#include <array>
#include <cmath>
#include <cstdio>
#include <cstring>
#include <limits>
#include <stdexcept>

namespace
{
template <class Fn>
void expectThrow(Fn &&fn, const char *expected, const char *label)
{
    try
    {
        fn();
    }
    catch (const char *reason)
    {
        if (std::strcmp(reason, expected) != 0)
        {
            std::fprintf(stderr, "[FAIL] %s: expected \"%s\", got \"%s\"\n", label, expected, reason);
            throw std::runtime_error(label);
        }
        return;
    }
    std::fprintf(stderr, "[FAIL] %s: expected exception \"%s\" was not thrown\n", label, expected);
    throw std::runtime_error(label);
}

ultra::Poly makeValidBox()
{
    ultra::Poly poly{};
    poly.init({0.48, 0.48, 0.48});
    return poly;
}

void testFaceAndPolyBounds()
{
    ultra::Face emptyFace{};
    emptyFace.size = 0;
    expectThrow([&] { emptyFace.orient({0, 0, 1}); }, "invalid face size", "Face::orient size=0");

    ultra::Face smallFace{};
    smallFace.size = 2;
    expectThrow([&] { smallFace.orient({0, 0, 1}); }, "invalid face size", "Face::orient size=2");

    ultra::Face overFace{};
    overFace.size = 33;
    expectThrow([&] { overFace.orient({0, 0, 1}); }, "invalid face size", "Face::orient size=33");

    ultra::Poly emptyFacePoly{};
    emptyFacePoly.n = 1;
    emptyFacePoly.faces[0].size = 0;
    expectThrow([&] { emptyFacePoly.cut({1, 0, 0}, 0.0, 0); }, "invalid face size", "Poly::cut size=0");
    expectThrow([&] { (void)emptyFacePoly.centroid({0, 0, 0}); }, "invalid face size", "Poly::centroid size=0");

    ultra::Poly overFacePoly{};
    overFacePoly.n = 1;
    overFacePoly.faces[0].size = 33;
    expectThrow([&] { overFacePoly.cut({1, 0, 0}, 0.0, 0); }, "invalid face size", "Poly::cut size=33");
    expectThrow([&] { (void)overFacePoly.centroid({0, 0, 0}); }, "invalid face size", "Poly::centroid size=33");

    ultra::Poly negCountPoly{};
    negCountPoly.n = -1;
    expectThrow([&] { negCountPoly.cut({1, 0, 0}, 0.0, 0); }, "invalid poly face count", "Poly::cut n=-1");
    expectThrow([&] { (void)negCountPoly.centroid({0, 0, 0}); }, "invalid poly face count", "Poly::centroid n=-1");

    ultra::Poly overCountPoly{};
    overCountPoly.n = 29;
    expectThrow([&] { overCountPoly.cut({1, 0, 0}, 0.0, 0); }, "invalid poly face count", "Poly::cut n=29");
    expectThrow([&] { (void)overCountPoly.centroid({0, 0, 0}); }, "invalid poly face count", "Poly::centroid n=29");
}

void testShardCompilePeerAndBounds()
{
    ultra::Poly peer32 = makeValidBox();
    peer32.faces[0].peer = 32;
    ultra::Shard s1{};
    expectThrow([&] { s1.compile(peer32, {0, 0, 0}); }, "invalid peer index", "Shard::compile peer=32");

    ultra::Poly peerF = makeValidBox();
    peerF.faces[0].peer = ultra::F;
    ultra::Shard s2{};
    expectThrow([&] { s2.compile(peerF, {0, 0, 0}); }, "invalid peer index", "Shard::compile peer=F");

    ultra::Poly badFace = makeValidBox();
    badFace.faces[0].size = 0;
    ultra::Shard s3{};
    expectThrow([&] { s3.compile(badFace, {0, 0, 0}); }, "invalid face size", "Shard::compile face size=0");

    ultra::Poly overFace = makeValidBox();
    overFace.faces[0].size = 33;
    ultra::Shard s4{};
    expectThrow([&] { s4.compile(overFace, {0, 0, 0}); }, "invalid face size", "Shard::compile face size=33");

    ultra::Poly badCount{};
    badCount.n = -1;
    ultra::Shard s5{};
    expectThrow([&] { s5.compile(badCount, {0, 0, 0}); }, "invalid poly face count", "Shard::compile n=-1");

    badCount.n = 29;
    ultra::Shard s6{};
    expectThrow([&] { s6.compile(badCount, {0, 0, 0}); }, "invalid poly face count", "Shard::compile n=29");
}

void testFractureBuildSeedsAndBounds()
{
    std::array<ultra::Site, ultra::F> seeds{};
    for (int i = 0; i < ultra::F; ++i)
    {
        seeds[i] = {0.02 * i - 0.2, 0.01 * i - 0.1, 0.015 * i - 0.15};
    }
    const ultra::Site validHalf{0.48, 0.48, 0.48};
    ultra::Poly cell{};

    expectThrow(
        [&] { ultra::Fracture::build(cell, nullptr, 0, validHalf); },
        "invalid fracture seed",
        "Fracture::build seeds=nullptr");
    expectThrow(
        [&] { ultra::Fracture::build(cell, seeds.data(), -1, validHalf); },
        "invalid fracture seed",
        "Fracture::build owner=-1");
    expectThrow(
        [&] { ultra::Fracture::build(cell, seeds.data(), ultra::F, validHalf); },
        "invalid fracture seed",
        "Fracture::build owner=F");

    const double nanVal = std::numeric_limits<double>::quiet_NaN();
    const double infVal = std::numeric_limits<double>::infinity();
    expectThrow(
        [&] { ultra::Fracture::build(cell, seeds.data(), 0, {0.0, 0.48, 0.48}); },
        "invalid fracture bounds",
        "Fracture::build half.x=0");
    expectThrow(
        [&] { ultra::Fracture::build(cell, seeds.data(), 0, {0.48, -0.1, 0.48}); },
        "invalid fracture bounds",
        "Fracture::build half.y<0");
    expectThrow(
        [&] { ultra::Fracture::build(cell, seeds.data(), 0, {0.48, 0.48, nanVal}); },
        "invalid fracture bounds",
        "Fracture::build half.z=NaN");
    expectThrow(
        [&] { ultra::Fracture::build(cell, seeds.data(), 0, {infVal, 0.48, 0.48}); },
        "invalid fracture bounds",
        "Fracture::build half.x=Inf");
}

void testValidFractureSanity()
{
    ultra::Random rng{20261219u};
    ultra::Fracture fracture{};
    fracture.split(rng);
    if (!fracture.broken || fracture.bonds <= 0)
    {
        throw std::runtime_error("valid fracture split failed");
    }
}
} // namespace

int main()
{
    testFaceAndPolyBounds();
    testShardCompilePeerAndBounds();
    testFractureBuildSeedsAndBounds();
    testValidFractureSanity();
    std::printf("l159_abi_asan_tests: ALL PASSED\n");
    return 0;
}
