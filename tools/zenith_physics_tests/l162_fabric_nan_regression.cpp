// 【模块职责】对 fabric_oracle 的 NaN/Inf 负对照与 10000 组正对照进行独立回归验证。
// 【上游入口与下游输出】直接链接 fabric_oracle.cpp，不依赖 numpy 或外部资产，返回进程退出码 0/1。
// 【线程模型与不变量】单线程确定性执行，覆盖相对轨迹校验、双帧审计与内部算术溢出边界。
// 【安全修改指南（供人类与轻量 AI 阅读）】新增或调整 fabric_oracle 输入校验后须保留全部负对照并重跑本回归。
#include "zenith_fabric_types.h"
#include <cmath>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <limits>

namespace
{
struct Report
{
    std::uint64_t queries;
    std::uint64_t discarded;
    std::uint64_t polynomial;
    std::uint64_t splits;
    std::uint64_t intersections;
    std::uint64_t undecided;
    double minimum;
    double landmarks;
    double rotation;
};
} // namespace

extern "C" int fabric_audit(const KpuFabricFrame *old, const KpuFabricFrame *now,
                            const KpuFabricPose *source, Report *report);
extern "C" int fabric_control(std::uint32_t seed);
extern "C" int fabric_relative_check(const double *values);

namespace
{
constexpr int kFrom[KPU_FABRIC_CAGES]{5, 4, 3, 2, 0, 14, 7, 8, 11, 12, 14, 15, 17, 18};
constexpr int kTo[KPU_FABRIC_CAGES]{5, 5, 4, 3, 2, 17, 8, 9, 12, 13, 15, 16, 18, 19};

void requireCheck(bool condition, const char *label, int actual)
{
    if (!condition)
    {
        std::fprintf(stderr, "FAIL: %s (rc=%d)\n", label, actual);
        std::exit(1);
    }
}

void buildValidFixtures(KpuFabricPose &pose, KpuFabricFrame &oldFrame, KpuFabricFrame &nowFrame)
{
    pose = {};
    for (int i = 0; i < KPU_FABRIC_MARKERS; ++i)
    {
        pose.landmarks[i][0] = 0.05 * static_cast<double>(i);
        pose.landmarks[i][1] = 0.1 * static_cast<double>(i % 5);
        pose.landmarks[i][2] = 0.02 * static_cast<double>(i % 3);
    }
    nowFrame = {};
    nowFrame.basis[0][0] = 1.;
    nowFrame.basis[1][1] = 1.;
    nowFrame.basis[2][2] = 1.;
    for (int j = 0; j < KPU_FABRIC_CAGES; ++j)
    {
        for (int axis = 0; axis < 3; ++axis)
        {
            nowFrame.tubes[j][axis] = pose.landmarks[kFrom[j]][axis];
            nowFrame.tubes[j][axis + 3] = pose.landmarks[kTo[j]][axis];
        }
        nowFrame.tubes[j][6] = 0.1;
        nowFrame.tubes[j][7] = 0.1;
        nowFrame.tubes[j][8] = 0.1;
    }
    for (int i = 0; i < KPU_FABRIC_NODES; ++i)
    {
        nowFrame.xyz[i][0] = 10. + 0.01 * static_cast<double>(i);
        nowFrame.xyz[i][1] = 10.;
        nowFrame.xyz[i][2] = 10.;
    }
    for (int i = 0; i < KPU_FABRIC_RODS; ++i)
    {
        nowFrame.directors[i][0] = 1.;
    }
    oldFrame = nowFrame;
}

void testRelativeNegativeControls()
{
    const double nan = std::numeric_limits<double>::quiet_NaN();
    const double inf = std::numeric_limits<double>::infinity();

    // Case B1: 有限起点 (a.dot(a-b) < 0) + NaN 终点
    const double caseB1[12]{0., 2., 0., 0., 3., 0., nan, nan, nan, nan, nan, nan};
    requireCheck(fabric_relative_check(caseB1) == -2, "relative Case B1", fabric_relative_check(caseB1));

    // Case B2: x=2 起点 + NaN x 终点
    const double caseB2[12]{2., 0., 0., 2., 1., 0., nan, 0., 0., 2., 1., 0.};
    requireCheck(fabric_relative_check(caseB2) == -2, "relative Case B2", fabric_relative_check(caseB2));

    // Case B3: 全 NaN
    const double caseB3[12]{nan, nan, nan, nan, nan, nan, nan, nan, nan, nan, nan, nan};
    requireCheck(fabric_relative_check(caseB3) == -2, "relative Case B3", fabric_relative_check(caseB3));

    // Case B4: terms[0]=12>=0 + NaN 终点
    const double caseB4[12]{2., 2., 0., 2., 0., 0., nan, nan, nan, nan, nan, nan};
    requireCheck(fabric_relative_check(caseB4) == -2, "relative Case B4", fabric_relative_check(caseB4));

    // +Inf / -Inf 与 nullptr 负对照
    const double casePosInf[12]{2., 0., 0., 2., 1., 0., inf, 0., 0., 2., 1., 0.};
    requireCheck(fabric_relative_check(casePosInf) == -2, "relative +Inf", fabric_relative_check(casePosInf));

    const double caseNegInf[12]{-inf, 0., 0., 2., 1., 0., 2., 0., 0., 2., 1., 0.};
    requireCheck(fabric_relative_check(caseNegInf) == -2, "relative -Inf", fabric_relative_check(caseNegInf));

    const int rcNull = fabric_relative_check(nullptr);
    requireCheck(rcNull == -2, "relative nullptr", rcNull);

    // 极大有限坐标在四次 Bernstein 计算中溢出为 Inf/NaN，不得误判为安全(1)
    const double caseOverflow[12]{2., 1.e200, 0., 2., -1.e200, 0., 0., 1.e200, 2., 0., -1.e200, 2.};
    const int rcOverflow = fabric_relative_check(caseOverflow);
    requireCheck(rcOverflow == -1, "relative extreme finite overflow", rcOverflow);
}

void assertAuditRejected(const KpuFabricFrame &oldFrame, const KpuFabricFrame &nowFrame,
                         const KpuFabricPose &pose, const char *label)
{
    Report report{};
    report.minimum = std::numeric_limits<double>::infinity();
    const int rc = fabric_audit(&oldFrame, &nowFrame, &pose, &report);
    requireCheck(rc < 0, label, rc);
    requireCheck(report.intersections == 0 && report.undecided == 0, label, rc);
}

void testAuditNegativeControls()
{
    const double nan = std::numeric_limits<double>::quiet_NaN();
    const double inf = std::numeric_limits<double>::infinity();
    KpuFabricPose pose{};
    KpuFabricFrame baseOld{};
    KpuFabricFrame baseNow{};
    buildValidFixtures(pose, baseOld, baseNow);

    {
        KpuFabricFrame badOld = baseOld;
        badOld.tubes[0][0] = nan;
        assertAuditRejected(badOld, baseNow, pose, "audit old.tubes[0][0]=NaN");
    }
    {
        KpuFabricFrame badOld = baseOld;
        badOld.origin[0] = nan;
        assertAuditRejected(badOld, baseNow, pose, "audit old.origin[0]=NaN");
    }
    {
        KpuFabricFrame badOld = baseOld;
        badOld.basis[0][0] = nan;
        assertAuditRejected(badOld, baseNow, pose, "audit old.basis[0][0]=NaN");
    }
    {
        KpuFabricFrame badNow = baseNow;
        badNow.xyz[17][0] = nan;
        assertAuditRejected(baseOld, badNow, pose, "audit now.xyz[17][0]=NaN");
    }
    {
        KpuFabricFrame badOld = baseOld;
        badOld.tubes[0][6] = nan;
        assertAuditRejected(badOld, baseNow, pose, "audit old.tubes[0][6]=NaN");
    }
    {
        KpuFabricFrame badOld = baseOld;
        badOld.tubes[0][0] = inf;
        assertAuditRejected(badOld, baseNow, pose, "audit old.tubes[0][0]=+Inf");
    }
}

void testPositiveControls()
{
    for (std::uint32_t seed = 1; seed <= 10000; ++seed)
    {
        const int rc = fabric_control(seed);
        requireCheck(rc == 1, "fabric_control positive seed", rc);
    }

    KpuFabricPose pose{};
    KpuFabricFrame oldFrame{};
    KpuFabricFrame nowFrame{};
    buildValidFixtures(pose, oldFrame, nowFrame);
    Report report{};
    report.minimum = std::numeric_limits<double>::infinity();
    const int rc = fabric_audit(&oldFrame, &nowFrame, &pose, &report);
    requireCheck(rc == 1, "audit valid frames rc", rc);
    requireCheck(report.intersections == 0, "audit valid frames intersections",
                 static_cast<int>(report.intersections));
    requireCheck(report.undecided == 0, "audit valid frames undecided",
                 static_cast<int>(report.undecided));
    requireCheck(report.queries == KPU_FABRIC_NODES * KPU_FABRIC_CAGES, "audit valid frames queries",
                 static_cast<int>(report.queries));
}
} // namespace

int main()
{
    testRelativeNegativeControls();
    testAuditNegativeControls();
    testPositiveControls();
    std::printf("l162_fabric_nan_regression: PASS (relative=8, audit_neg=6, control=10000, audit_pos=1)\n");
    return 0;
}
