// 【模块职责】验证 Pattern::measure() 重入幂等性与 Pattern::add() 容量守卫，覆盖栈/堆重复绑定与越界防护。
// 【上游入口与下游输出】直接包含 fabric_solver.hpp；在 ASAN/UBSAN 下独立编译运行并输出回归通过结果。
// 【线程模型与不变量】单线程确定性回归；重复绑定后 material.count 恒为 595 且与全新实例逐位一致。
// 【安全修改指南（供人类与轻量 AI 阅读）】用 g++ -std=c++20 -fsanitize=address,undefined 编译并执行本文件。
#include "fabric_solver.hpp"
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <memory>

namespace
{
using namespace zenith::fabric;

constexpr int kExpectedEdges = 595;

void require(bool condition, const char *message)
{
    if (!condition)
    {
        std::fprintf(stderr, "FAIL: %s\n", message);
        std::exit(1);
    }
}

KpuFabricPose makeValidPose(double scale, double roll, double windX)
{
    constexpr double kRest[KPU_FABRIC_MARKERS][3] = {
        {0.00, 0.97, 0.00},  {0.00, 1.08, 0.00},  {0.00, 1.21, 0.00},  {0.00, 1.38, 0.00},
        {0.00, 1.50, 0.00},  {0.00, 1.67, 0.00},  {-0.10, 1.43, 0.00}, {-0.22, 1.40, 0.00},
        {-0.38, 1.19, 0.02}, {-0.46, 1.00, 0.06}, {0.10, 1.43, 0.00},  {0.22, 1.40, 0.00},
        {0.38, 1.19, 0.02},  {0.46, 1.00, 0.06},  {-0.13, 0.92, 0.00}, {-0.14, 0.51, 0.025},
        {-0.13, 0.085, 0.02}, {0.13, 0.92, 0.00}, {0.14, 0.51, 0.025}, {0.13, 0.085, 0.02},
    };
    KpuFabricPose pose{};
    for (int i = 0; i < KPU_FABRIC_MARKERS; ++i)
    {
        pose.landmarks[i][0] = kRest[i][0] * scale;
        pose.landmarks[i][1] = kRest[i][1] * scale;
        pose.landmarks[i][2] = kRest[i][2] * scale;
    }
    pose.wind[0] = windX;
    pose.wind[1] = 0.0;
    pose.wind[2] = 0.0;
    pose.roll = roll;
    return pose;
}

KpuFabricPose makeInvalidFitPose()
{
    KpuFabricPose pose = makeValidPose(1.0, 0.0, 0.0);
    // Collapse neck onto pelvis so Body::fit() fails immediately.
    pose.landmarks[4][0] = pose.landmarks[0][0];
    pose.landmarks[4][1] = pose.landmarks[0][1];
    pose.landmarks[4][2] = pose.landmarks[0][2];
    return pose;
}

KpuFabricPose makeInvalidCagePose()
{
    KpuFabricPose pose = makeValidPose(1.0, 0.0, 0.0);
    // Collapse right lower leg segment so Body::fit() succeeds but Shape::measure() fails midway.
    pose.landmarks[19][0] = pose.landmarks[18][0];
    pose.landmarks[19][1] = pose.landmarks[18][1];
    pose.landmarks[19][2] = pose.landmarks[18][2];
    return pose;
}

void verifyMatchesFresh(const Garment &reused, const KpuFabricPose &pose, const char *label)
{
    auto fresh = std::make_unique<Garment>();
    require(fresh->bind(pose), "fresh Garment::bind() failed");
    require(reused.material.count == kExpectedEdges, label);
    require(fresh->material.count == kExpectedEdges, "fresh count != 595");
    require(reused.material.width == fresh->material.width, "width mismatch");
    require(reused.material.height == fresh->material.height, "height mismatch");
    require(reused.material.length == fresh->material.length, "length mismatch");
    for (int i = 0; i < kExpectedEdges; ++i)
    {
        const auto &a = reused.material.edges[i];
        const auto &b = fresh->material.edges[i];
        require(a.a == b.a && a.b == b.b && a.rest == b.rest && a.alpha == b.alpha &&
                    a.inverse == b.inverse,
                "edge mismatch after rebind");
    }
#ifdef ZENITH_ROD_LANES
    for (int q = 0; q < links / 4; ++q)
    {
        const auto &a = reused.material.quads[q];
        const auto &b = fresh->material.quads[q];
        require(a.eligible == b.eligible && a.rest == b.rest && a.alpha == b.alpha &&
                    a.inverse == b.inverse,
                "quad mismatch after rebind");
    }
#endif
    KpuFabricFrame frameReused{};
    KpuFabricFrame frameFresh{};
    reused.snapshot(frameReused);
    fresh->snapshot(frameFresh);
    require(std::memcmp(&frameReused, &frameFresh, sizeof(KpuFabricFrame)) == 0,
            "snapshot mismatch after rebind");
}

void runRepeatedBindSequence(Garment &garment, const char *layout)
{
    const KpuFabricPose poseA = makeValidPose(1.0, 0.0, 0.0);
    const KpuFabricPose poseB = makeValidPose(1.12, 0.15, 1.5);
    const KpuFabricPose poseC = makeValidPose(0.92, -0.1, -0.8);
    const KpuFabricPose badFit = makeInvalidFitPose();
    const KpuFabricPose badCage = makeInvalidCagePose();

    // 5 consecutive bind() calls including failed poses followed by valid retries.
    require(garment.bind(poseA), "bind #1 failed");
    verifyMatchesFresh(garment, poseA, layout);

    require(!garment.bind(badFit), "bind #2 (badFit) unexpectedly succeeded");

    require(garment.bind(poseB), "bind #3 (retry after badFit) failed");
    verifyMatchesFresh(garment, poseB, layout);

    require(!garment.bind(badCage), "bind #4 (badCage) unexpectedly succeeded");
    require(garment.material.count == 0, "count was not reset on failed Pattern::measure()");

    require(garment.bind(poseC), "bind #5 (retry after badCage) failed");
    verifyMatchesFresh(garment, poseC, layout);

    // 5 additional consecutive valid bind() calls to stress repeated re-entry.
    for (int iter = 0; iter < 5; ++iter)
    {
        const KpuFabricPose pose = makeValidPose(0.95 + 0.04 * iter, 0.05 * iter, 0.2 * iter);
        require(garment.bind(pose), "repeated valid bind failed");
        verifyMatchesFresh(garment, pose, layout);
    }
}

void testCapacityGuards()
{
    Nodes rest{};
    for (int i = 0; i < points; ++i)
    {
        rest[i] = {double(i % 10) * 0.05, double(i / 10) * 0.05, 0.0};
    }

    Pattern pattern{};
    pattern.count = -1;
    require(!pattern.add(rest, 0, 1, 1.5e-7), "add() accepted negative count");
    require(pattern.count == -1, "negative count modified");

    pattern.count = links;
    require(!pattern.add(rest, 0, 1, 1.5e-7), "add() accepted count == links");
    require(pattern.count == links, "full count modified");

    pattern.count = links - 10;
    require(!pattern.connect(rest), "connect() succeeded despite insufficient capacity");
    require(pattern.count == links, "connect() did not stop at links capacity");

    // measure() must recover cleanly from a saturated Pattern.
    Body body{};
    const KpuFabricPose pose = makeValidPose(1.0, 0.0, 0.0);
    require(body.fit(pose), "body.fit failed");
    require(pattern.measure(body, rest), "measure() failed to recover from saturated Pattern");
    require(pattern.count == kExpectedEdges, "measure() did not produce 595 edges after recovery");
}
} // namespace

int main()
{
    // Stack-allocated Garment.
    {
        Garment stackGarment{};
        runRepeatedBindSequence(stackGarment, "stack");
    }

    // Heap-allocated Garment.
    {
        auto heapGarment = std::make_unique<Garment>();
        runRepeatedBindSequence(*heapGarment, "heap");
    }

    // Direct Pattern::add() / connect() capacity guards.
    testCapacityGuards();

    std::printf("PASS: l161_material_rods_test (edges=%d, links=%d)\n", kExpectedEdges, links);
    return 0;
}
