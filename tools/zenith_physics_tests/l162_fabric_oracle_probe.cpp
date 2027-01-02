// 【模块职责】离线执行布料连续碰撞神谕回归、1 ULP/NaN 负对照、t=1/3 贴边观测与只读退化除零探测。
// 【上游入口与下游输出】由 l162_fabric_gate.py 编译并运行；向 stdout 输出单行结构化 JSON 观测结果。
// 【线程模型与不变量】单线程确定性种子；只读引用 zenith/physics 头文件，绝不伪造核心求解器退化修复。
// 【安全修改指南（供人类与轻量 AI 阅读）】保持与 fabric_oracle.cpp 符号签名一致；退化探针仅如实上报基线。
#include "fabric_solver.hpp"
#include <cmath>
#include <cstdint>
#include <cstdio>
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

extern "C" int fabric_audit(const KpuFabricFrame *old, const KpuFabricFrame *now,
                            const KpuFabricPose *source, Report *report);
extern "C" int fabric_audit_strict(const KpuFabricFrame *old, const KpuFabricFrame *now,
                                   const KpuFabricPose *source, const KpuFabricFrame *reference,
                                   Report *report);
extern "C" int fabric_control(std::uint32_t seed);
extern "C" int fabric_relative_check(const double *values);

struct Rng
{
    std::uint32_t state;

    double next()
    {
        state ^= state << 13;
        state ^= state >> 17;
        state ^= state << 5;
        return state / 4294967296.;
    }
};

KpuFabricPose syntheticPose()
{
    KpuFabricPose pose{};
    const double pts[KPU_FABRIC_MARKERS][3]{
        {0.00, 0.95, 0.00}, {0.00, 1.05, 0.00}, {0.00, 1.15, 0.00}, {0.00, 1.28, 0.00},
        {0.00, 1.42, 0.00}, {0.00, 1.56, 0.00}, {-0.08, 1.40, 0.00}, {-0.18, 1.38, 0.00},
        {-0.22, 1.12, 0.00}, {-0.24, 0.88, 0.02}, {0.08, 1.40, 0.00}, {0.18, 1.38, 0.00},
        {0.22, 1.12, 0.00}, {0.24, 0.88, 0.02}, {-0.10, 0.90, 0.00}, {-0.11, 0.50, 0.00},
        {-0.11, 0.10, 0.00}, {0.10, 0.90, 0.00}, {0.11, 0.50, 0.00}, {0.11, 0.10, 0.00},
    };
    for (int i = 0; i < KPU_FABRIC_MARKERS; ++i)
    {
        for (int k = 0; k < 3; ++k)
        {
            pose.landmarks[i][k] = pts[i][k];
        }
    }
    pose.wind[0] = 0.5;
    pose.roll = 0.02;
    return pose;
}

bool runDeterministicSeeds(int &controlPassed, int &grazingPassed, int &crossingPassed)
{
    controlPassed = 0;
    grazingPassed = 0;
    crossingPassed = 0;
    for (std::uint32_t seed = 1; seed <= 10000; ++seed)
    {
        if (fabric_control(seed) != 1)
        {
            return false;
        }
        ++controlPassed;
    }
    Rng rng{0x9e3779b9U};
    for (int seed = 1; seed <= 5000; ++seed)
    {
        const double z = 0.5 + rng.next() * 1.5;
        const double xClear = 1.0 + 1.e-6 + rng.next() * 0.5;
        const double ySpan = 0.4 + rng.next() * 2.0;
        const double safe[12]{xClear, -ySpan, -z, xClear, -ySpan, z, xClear, ySpan, -z, xClear, ySpan, z};
        if (fabric_relative_check(safe) != 1)
        {
            return false;
        }
        ++grazingPassed;
        const double xHit = 0.2 + rng.next() * 0.7;
        const double cross[12]{xHit, -ySpan, -z, xHit, -ySpan, z, -xHit, ySpan, -z, -xHit, ySpan, z};
        if (fabric_relative_check(cross) != 0)
        {
            return false;
        }
        ++crossingPassed;
    }
    return true;
}

struct StrictStats
{
    bool baselineOk = false;
    int total = 0;
    int detected = 0;
};

StrictStats runOneUlpControls(const KpuFabricFrame &oldFrame, const KpuFabricFrame &nowFrame,
                              const KpuFabricPose &pose)
{
    StrictStats stats{};
    Report rep{};
    rep.minimum = std::numeric_limits<double>::infinity();
    const int baseAudit = fabric_audit(&oldFrame, &nowFrame, &pose, &rep);
    Report strictRep{};
    strictRep.minimum = std::numeric_limits<double>::infinity();
    const int baseStrict = fabric_audit_strict(&oldFrame, &nowFrame, &pose, &nowFrame, &strictRep);
    const int baseNoRef = fabric_audit_strict(&oldFrame, &nowFrame, &pose, nullptr, &strictRep);
    stats.baselineOk = (baseAudit == 1 && baseStrict == 1 && baseNoRef == 1
                        && strictRep.intersections == 0 && strictRep.undecided == 0);
    const double inf = std::numeric_limits<double>::infinity();
    auto testReject = [&](const KpuFabricFrame &mutated, const KpuFabricFrame *ref) {
        Report r{};
        r.minimum = inf;
        ++stats.total;
        if (fabric_audit_strict(&oldFrame, &mutated, &pose, ref, &r) < 0)
        {
            ++stats.detected;
        }
    };
    KpuFabricFrame tube1 = nowFrame;
    tube1.tubes[0][0] = std::nextafter(tube1.tubes[0][0], inf);
    testReject(tube1, nullptr);
    testReject(tube1, &nowFrame);

    KpuFabricFrame basis1 = nowFrame;
    basis1.basis[0][0] = std::nextafter(basis1.basis[0][0], inf);
    testReject(basis1, nullptr);
    testReject(basis1, &nowFrame);

    KpuFabricFrame origin1 = nowFrame;
    origin1.origin[0] = std::nextafter(origin1.origin[0], inf);
    testReject(origin1, nullptr);

    KpuFabricFrame dir1 = nowFrame;
    dir1.directors[0][0] = std::nextafter(dir1.directors[0][0], inf);
    testReject(dir1, &nowFrame);

    KpuFabricFrame vtx1 = nowFrame;
    vtx1.xyz[17][0] = std::nextafter(vtx1.xyz[17][0], inf);
    testReject(vtx1, &nowFrame);

    KpuFabricFrame vtx1mm = nowFrame;
    vtx1mm.xyz[17][0] += 1.e-3;
    testReject(vtx1mm, &nowFrame);
    return stats;
}

struct RejectStats
{
    int total = 0;
    int rejected = 0;

    bool ok() const { return total > 0 && rejected == total; }
};

const char *boolJson(bool value) { return value ? "true" : "false"; }

void expectRc(RejectStats &stats, int actual, int expected)
{
    ++stats.total;
    if (actual == expected)
    {
        ++stats.rejected;
    }
}

void checkAuditPair(RejectStats &stats, const KpuFabricFrame *a, const KpuFabricFrame *b,
                    const KpuFabricPose *p, const KpuFabricFrame *ref, int expectAudit, int expectStrict)
{
    const double inf = std::numeric_limits<double>::infinity();
    Report rAudit{};
    rAudit.minimum = inf;
    expectRc(stats, fabric_audit(a, b, p, &rAudit), expectAudit);
    Report rStrict{};
    rStrict.minimum = inf;
    expectRc(stats, fabric_audit_strict(a, b, p, ref, &rStrict), expectStrict);
}

void checkNonFiniteFrameCases(RejectStats &stats, const KpuFabricFrame &oldFrame,
                              const KpuFabricFrame &nowFrame, const KpuFabricPose &pose, double badVal)
{
    KpuFabricFrame fOrigin = oldFrame;
    fOrigin.origin[0] = badVal;
    checkAuditPair(stats, &fOrigin, &nowFrame, &pose, &nowFrame, -2, -2);

    KpuFabricFrame fOldBasis = oldFrame;
    fOldBasis.basis[0][0] = badVal;
    checkAuditPair(stats, &fOldBasis, &nowFrame, &pose, &nowFrame, -2, -2);

    KpuFabricFrame fNowBasis = nowFrame;
    fNowBasis.basis[1][2] = badVal;
    checkAuditPair(stats, &oldFrame, &fNowBasis, &pose, &fNowBasis, -2, -2);

    KpuFabricFrame fTubes = oldFrame;
    fTubes.tubes[0][0] = badVal;
    checkAuditPair(stats, &fTubes, &nowFrame, &pose, &nowFrame, -2, -2);

    KpuFabricFrame fXyz = nowFrame;
    fXyz.xyz[0][0] = badVal;
    checkAuditPair(stats, &oldFrame, &fXyz, &pose, &fXyz, -2, -2);

    KpuFabricFrame fDir = nowFrame;
    fDir.directors[0][0] = badVal;
    checkAuditPair(stats, &oldFrame, &fDir, &pose, &fDir, -2, -2);

    KpuFabricPose pBad = pose;
    pBad.landmarks[0][0] = badVal;
    checkAuditPair(stats, &oldFrame, &nowFrame, &pBad, &nowFrame, -2, -2);
}

RejectStats runNanRejection(const KpuFabricFrame &oldFrame, const KpuFabricFrame &nowFrame,
                            const KpuFabricPose &pose)
{
    RejectStats stats{};
    const double nanVal = std::numeric_limits<double>::quiet_NaN();
    for (int i = 0; i < 12; ++i)
    {
        double vals[12]{2., 0., 0., 2., 0., 1., 2., 1., 0., 2., 1., 1.};
        vals[i] = nanVal;
        expectRc(stats, fabric_relative_check(vals), -2);
    }
    checkNonFiniteFrameCases(stats, oldFrame, nowFrame, pose, nanVal);
    return stats;
}

RejectStats runInfRejection(const KpuFabricFrame &oldFrame, const KpuFabricFrame &nowFrame,
                            const KpuFabricPose &pose)
{
    RejectStats stats{};
    const double infVal = std::numeric_limits<double>::infinity();
    for (const double bad : {infVal, -infVal})
    {
        for (int i = 0; i < 12; ++i)
        {
            double vals[12]{2., 0., 0., 2., 0., 1., 2., 1., 0., 2., 1., 1.};
            vals[i] = bad;
            expectRc(stats, fabric_relative_check(vals), -2);
        }
        checkNonFiniteFrameCases(stats, oldFrame, nowFrame, pose, bad);
    }
    return stats;
}

RejectStats runNullptrRejection(const KpuFabricFrame &oldFrame, const KpuFabricFrame &nowFrame,
                                const KpuFabricPose &pose)
{
    RejectStats stats{};
    expectRc(stats, fabric_relative_check(nullptr), -2);
    checkAuditPair(stats, nullptr, &nowFrame, &pose, &nowFrame, -1, -1);
    checkAuditPair(stats, &oldFrame, nullptr, &pose, &nowFrame, -1, -1);
    checkAuditPair(stats, &oldFrame, &nowFrame, nullptr, &nowFrame, -1, -1);
    expectRc(stats, fabric_audit(&oldFrame, &nowFrame, &pose, nullptr), -1);
    expectRc(stats, fabric_audit_strict(&oldFrame, &nowFrame, &pose, &nowFrame, nullptr), -1);
    return stats;
}

RejectStats runDegenerateRadiusRejection(const KpuFabricFrame &oldFrame, const KpuFabricFrame &nowFrame,
                                         const KpuFabricPose &pose)
{
    RejectStats stats{};
    const double infVal = std::numeric_limits<double>::infinity();
    const double nanVal = std::numeric_limits<double>::quiet_NaN();
    for (const double nonFinite : {nanVal, infVal, -infVal})
    {
        KpuFabricFrame badNow = nowFrame;
        badNow.tubes[0][6] = nonFinite;
        checkAuditPair(stats, &oldFrame, &badNow, &pose, nullptr, -2, -2);
        Report rRef{};
        rRef.minimum = infVal;
        expectRc(stats, fabric_audit_strict(&oldFrame, &badNow, &pose, &badNow, &rRef), -2);
    }
    for (const double badRadius : {0.0, -0.05})
    {
        KpuFabricFrame badOld = oldFrame;
        KpuFabricFrame badNow = nowFrame;
        badOld.tubes[0][6] = badRadius;
        badNow.tubes[0][6] = badRadius;
        checkAuditPair(stats, &badOld, &badNow, &pose, nullptr, -3, -3);
        Report rSelf{};
        rSelf.minimum = infVal;
        expectRc(stats, fabric_audit_strict(&badOld, &badNow, &pose, &badNow, &rSelf), -3);
    }
    KpuFabricFrame mismatchNow = nowFrame;
    mismatchNow.tubes[0][6] = oldFrame.tubes[0][6] * 1.5;
    checkAuditPair(stats, &oldFrame, &mismatchNow, &pose, nullptr, -3, -3);
    Report rSelf{};
    rSelf.minimum = infVal;
    expectRc(stats, fabric_audit_strict(&oldFrame, &mismatchNow, &pose, &mismatchNow, &rSelf), -3);
    Report rRef{};
    rRef.minimum = infVal;
    expectRc(stats, fabric_audit_strict(&oldFrame, &mismatchNow, &pose, &nowFrame, &rRef), -5);
    return stats;
}

RejectStats runControlOutOfRange()
{
    RejectStats stats{};
    expectRc(stats, fabric_control(0), -1);
    expectRc(stats, fabric_control(10001), -1);
    return stats;
}

int runOneThirdGrazing()
{
    const double x = std::nextafter(1.0, 0.0);
    const double vals[12]{
        x, -1.0, -0.5, x, -1.0, 0.5,
        x, 2.0, -0.5, x, 2.0, 0.5,
    };
    return fabric_relative_check(vals);
}

struct NanObservation
{
    bool isNan;
    bool signbit;
};

NanObservation probeSweepProjectZeroDelta()
{
    using namespace zenith::fabric;
    Sweep sweep{};
    sweep.inverse = {1., 1., 1.};
    sweep.start = {{0., 0., 0.}, {0., 0., 0.}};
    sweep.finish = {{0., 0., 0.}, {0., 0., 0.}};
    sweep.low = {-1., -1., -1.};
    sweep.high = {1., 1., 1.};
    Vector to{0., 0., 0.};
    Vector velocity{0., 0., 0.};
    sweep.project({0., 0., 0.}, to, velocity);
    return {std::isnan(to.x), std::signbit(to.x)};
}

NanObservation probeShearZeroLength()
{
    using namespace zenith::fabric;
    Nodes x{};
    Frames rot{};
    rot[0] = Rotation{1., {0., 0., 0.}};
    x[0] = {0., 0., 0.};
    x[1] = {0.1, 0., 0.};
    ConstraintPass pass{x, rot};
    pass.shear(0, 0, 0.0, false);
    const double sample = rot[0].scalar;
    return {std::isnan(sample), std::signbit(sample)};
}

const char *nanLabel(NanObservation obs)
{
    if (!obs.isNan)
    {
        return "finite";
    }
    return obs.signbit ? "-nan" : "nan";
}
} // namespace

int main()
{
    int controlPassed = 0, grazingPassed = 0, crossingPassed = 0;
    const bool seedsOk = runDeterministicSeeds(controlPassed, grazingPassed, crossingPassed);

    const KpuFabricPose pose = syntheticPose();
    zenith::fabric::Garment solver{};
    const bool boundOk = solver.bind(pose);
    KpuFabricFrame oldFrame{};
    KpuFabricFrame nowFrame{};
    solver.snapshot(oldFrame);
    const bool stepOk = boundOk && solver.advance(&pose, 1) == 1;
    solver.snapshot(nowFrame);

    const StrictStats ulp = runOneUlpControls(oldFrame, nowFrame, pose);
    const RejectStats nanStats = runNanRejection(oldFrame, nowFrame, pose);
    const RejectStats infStats = runInfRejection(oldFrame, nowFrame, pose);
    const RejectStats nullStats = runNullptrRejection(oldFrame, nowFrame, pose);
    const RejectStats radiusStats = runDegenerateRadiusRejection(oldFrame, nowFrame, pose);
    const RejectStats rangeStats = runControlOutOfRange();
    const int oneThirdRc = runOneThirdGrazing();
    const NanObservation sweepObs = probeSweepProjectZeroDelta();
    const NanObservation shearObs = probeShearZeroLength();

    const bool ulpDetected = ulp.baselineOk && ulp.total > 0 && ulp.detected == ulp.total;
    const bool ok = seedsOk && stepOk && ulpDetected && nanStats.ok() && infStats.ok()
                    && nullStats.ok() && radiusStats.ok() && rangeStats.ok() && (oneThirdRc == 0);

    std::printf(
        "{\"seeds\":%d,\"control_seeds\":%d,\"grazing_seeds\":%d,\"crossing_seeds\":%d,"
        "\"solver_fixture_ok\":%s,\"strict_baseline_ok\":%s,"
        "\"one_ulp_controls_total\":%d,\"one_ulp_controls_detected\":%d,"
        "\"one_ulp_negative_control_detected\":%s,"
        "\"nan_cases_total\":%d,\"nan_cases_rejected\":%d,\"nan_inputs_rejected\":%s,"
        "\"inf_cases_total\":%d,\"inf_cases_rejected\":%d,\"inf_inputs_rejected\":%s,"
        "\"nullptr_cases_total\":%d,\"nullptr_cases_rejected\":%d,\"nullptr_inputs_rejected\":%s,"
        "\"degenerate_radius_cases_total\":%d,\"degenerate_radius_cases_rejected\":%d,"
        "\"degenerate_radius_rejected\":%s,"
        "\"control_out_of_range_cases_total\":%d,\"control_out_of_range_cases_rejected\":%d,"
        "\"control_out_of_range_rejected\":%s,"
        "\"t_one_third_grazing_rc\":%d,\"t_one_third_grazing_detected\":%s,"
        "\"readonly_solver_nan_baseline\":{"
        "\"sweep_project_zero_delta\":{\"source\":\"zenith/physics/swept_body.hpp:L389\","
        "\"observed\":\"%s\",\"is_nan\":%s,\"signbit\":%s,"
        "\"status\":\"readonly_baseline_pending_core_loop_fix\"},"
        "\"constraint_pass_shear_zero_length\":{\"source\":\"zenith/physics/material_rods.hpp:L337\","
        "\"observed\":\"%s\",\"is_nan\":%s,\"signbit\":%s,"
        "\"status\":\"readonly_baseline_pending_core_loop_fix\"}}}\n",
        controlPassed, controlPassed, grazingPassed, crossingPassed,
        boolJson(stepOk), boolJson(ulp.baselineOk),
        ulp.total, ulp.detected, boolJson(ulpDetected),
        nanStats.total, nanStats.rejected, boolJson(nanStats.ok()),
        infStats.total, infStats.rejected, boolJson(infStats.ok()),
        nullStats.total, nullStats.rejected, boolJson(nullStats.ok()),
        radiusStats.total, radiusStats.rejected, boolJson(radiusStats.ok()),
        rangeStats.total, rangeStats.rejected, boolJson(rangeStats.ok()),
        oneThirdRc, boolJson(oneThirdRc == 0),
        nanLabel(sweepObs), boolJson(sweepObs.isNan), boolJson(sweepObs.signbit),
        nanLabel(shearObs), boolJson(shearObs.isNan), boolJson(shearObs.signbit));
    return ok ? 0 : 1;
}
