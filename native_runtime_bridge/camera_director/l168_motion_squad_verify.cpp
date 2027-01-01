// 【模块职责】验证 motion_squad.hpp 解耦 sweep.hpp 后的 logTurn 边界行为与 Squad 调度/采样不变量。
// 【上游入口与下游输出】直接校验 zenith::cinema::logTurn、Squad 与 kpu_camera_shot/sample C 接口输出。
// 【线程模型与不变量】单线程确定性验证；-fno-fast-math 下双覆盖等价、微角线性分支、近 pi 与曲线约束均满足。
// 【安全修改指南（供人类与轻量 AI 阅读）】构建命令：g++ -std=c++20 -O2 -Wall -Wextra -Werror -ffp-contract=off -fno-fast-math -fno-associative-math -fsanitize=address,undefined -Iengine_physics_next engine_physics_next/zenith_camera.cpp native_runtime_bridge/camera_director/l168_motion_squad_verify.cpp -o /tmp/l168_motion_squad_verify && /tmp/l168_motion_squad_verify
#include "zenith_bridge.h"
#include "motion_squad.hpp"
#include <array>
#include <cmath>
#include <cstdio>
#include <cstring>
#include <numbers>
#include <vector>

namespace
{
using zenith::cinema::Rotation;
using zenith::cinema::Squad;
using zenith::cinema::Tree;
using zenith::cinema::Vector;
using zenith::cinema::exponential;
using zenith::cinema::logTurn;

Vector unitVector(Vector v)
{
    return v * (1. / v.norm());
}

bool exactEqual(Vector a, Vector b)
{
    return std::memcmp(&a.x, &b.x, sizeof(double)) == 0 &&
           std::memcmp(&a.y, &b.y, sizeof(double)) == 0 &&
           std::memcmp(&a.z, &b.z, sizeof(double)) == 0;
}

bool nearVector(Vector a, Vector b, double tol)
{
    return (a - b).norm() <= tol;
}

bool nearRotation(Rotation a, Rotation b, double tol)
{
    const Rotation diff = a.inverse() * b;
    return logTurn(diff).norm() <= tol;
}

void writeQuat(double *dst, Rotation q)
{
    dst[0] = q.scalar;
    dst[1] = q.axis.x;
    dst[2] = q.axis.y;
    dst[3] = q.axis.z;
}

bool verifyLogTurnIdentityAndMicroAngles()
{
    const Vector zero{0., 0., 0.};
    const Vector idPos = logTurn(Rotation{1., zero});
    const Vector idNeg = logTurn(Rotation{-1., zero});
    if (!(idPos.x == 0. && idPos.y == 0. && idPos.z == 0.) ||
        !(idNeg.x == 0. && idNeg.y == 0. && idNeg.z == 0.))
    {
        std::fprintf(stderr, "identity logTurn failed\n");
        return false;
    }

    const std::array<double, 4> tinyAngles{1.e-15, 5.e-13, 1.e-11, 1.e-6};
    const Vector axis = unitVector(Vector{1., -2., 3.});
    for (double angle : tinyAngles)
    {
        const Vector expected = axis * angle;
        const Rotation q = exponential(expected);
        const Vector actual = logTurn(q);
        if (!nearVector(actual, expected, 1.e-14))
        {
            std::fprintf(stderr, "micro-angle %.3e failed: err=%.3e\n", angle, (actual - expected).norm());
            return false;
        }
        const Rotation negQ{-q.scalar, q.axis * -1.};
        if (!exactEqual(actual, logTurn(negQ)))
        {
            std::fprintf(stderr, "micro-angle %.3e double-cover mismatch\n", angle);
            return false;
        }
    }

    // 显式核对 sine < 1e-12 分支逐位等于 axis * 2.0。
    const Rotation subThreshold{1., Vector{3.e-13, -4.e-13, 0.}};
    const Vector linear = logTurn(subThreshold);
    const Vector expectedLinear = subThreshold.axis * 2.;
    if (!exactEqual(linear, expectedLinear))
    {
        std::fprintf(stderr, "sub-threshold linear branch mismatch\n");
        return false;
    }
    return true;
}

bool verifyLogTurnHalfSpaceAndNearPi()
{
    const Vector axis = unitVector(Vector{0.2, 0.8, -0.56});
    const std::array<double, 5> angles{
        0.35,
        1.5707963267948966,
        std::numbers::pi - 1.e-4,
        std::numbers::pi - 1.e-7,
        std::numbers::pi - 1.e-10,
    };
    for (double angle : angles)
    {
        const Vector turn = axis * angle;
        const Rotation q = exponential(turn);
        const Vector posLog = logTurn(q);
        const Rotation negQ{-q.scalar, q.axis * -1.};
        const Vector negLog = logTurn(negQ);
        if (!exactEqual(posLog, negLog))
        {
            std::fprintf(stderr, "half-space double-cover mismatch at angle=%.12f\n", angle);
            return false;
        }
        if (!nearVector(posLog, turn, 1.e-11) || !nearRotation(exponential(posLog), q, 1.e-12))
        {
            std::fprintf(stderr, "near-pi logTurn round-trip failed at angle=%.12f\n", angle);
            return false;
        }
    }

    // 正好 pi 旋转（scalar == 0）应有限且范数等于 pi。
    const Rotation exactPi{0., axis};
    const Vector piLog = logTurn(exactPi);
    if (!std::isfinite(piLog.x) || !std::isfinite(piLog.y) || !std::isfinite(piLog.z) ||
        !(std::abs(piLog.norm() - std::numbers::pi) < 1.e-12))
    {
        std::fprintf(stderr, "exact pi logTurn failed: norm=%.17g\n", piLog.norm());
        return false;
    }
    return true;
}

KpuCameraPlan makeValidPlan(bool flipDoubleCover)
{
    const Rotation q0 = exponential(Vector{0.05, -0.35, 0.02});
    const Rotation q1 = exponential(Vector{0.08, -0.10, -0.01});
    const Rotation q2 = exponential(Vector{-0.04, 0.25, 0.03});
    const Rotation q3 = exponential(Vector{-0.06, 0.55, 0.01});

    KpuCameraPlan plan{};
    writeQuat(plan.wxyz + 0, q0);
    writeQuat(plan.wxyz + 4, flipDoubleCover ? Rotation{-q1.scalar, q1.axis * -1.} : q1);
    writeQuat(plan.wxyz + 8, flipDoubleCover ? Rotation{-q2.scalar, q2.axis * -1.} : q2);
    writeQuat(plan.wxyz + 12, q3);
    plan.pivot[0] = 8.;
    plan.pivot[1] = 2.5;
    plan.pivot[2] = 8.;
    plan.arm = 3.5;
    plan.requested = 1.2;
    return plan;
}

bool verifySquadScheduleAndSampling()
{
    const KpuCameraPlan planA = makeValidPlan(false);
    const KpuCameraPlan planB = makeValidPlan(true);

    Squad squadA{};
    Squad squadB{};
    if (!squadA.start(planA) || !squadA.schedule() || !squadB.start(planB) || !squadB.schedule())
    {
        std::fprintf(stderr, "Squad start/schedule failed on valid plan\n");
        return false;
    }
    if (!(squadA.duration >= planA.requested && squadA.duration <= 120.) ||
        !(std::isfinite(squadA.jerk) && squadA.jerk >= 0. && squadA.jerk <= 180.) ||
        !(std::isfinite(squadA.speed) && squadA.speed > 0.))
    {
        std::fprintf(stderr, "Squad schedule metrics out of bounds\n");
        return false;
    }
    if (!(std::abs(squadA.duration - squadB.duration) <= 1.e-12) ||
        !(std::abs(squadA.jerk - squadB.jerk) <= 1.e-10))
    {
        std::fprintf(stderr, "Squad double-cover invariance failed\n");
        return false;
    }

    const Rotation q1 = exponential(Vector{0.08, -0.10, -0.01});
    const Rotation q2 = exponential(Vector{-0.04, 0.25, 0.03});
    if (!nearRotation(squadA.sample(0.), q1, 1.e-12) || !nearRotation(squadA.sample(1.), q2, 1.e-12))
    {
        std::fprintf(stderr, "Squad endpoint interpolation mismatch\n");
        return false;
    }

    for (int i = 0; i <= 16; ++i)
    {
        const double u = i / 16.;
        const Rotation sA = squadA.sample(u);
        const Rotation sB = squadB.sample(u);
        if (!(std::abs(sA.norm2() - 1.) < 1.e-12) || !nearRotation(sA, sB, 1.e-12))
        {
            std::fprintf(stderr, "Squad sample(%g) norm or double-cover failed\n", u);
            return false;
        }
    }
    return true;
}

bool verifyCameraShotCApiAndRejection()
{
    std::vector<float> heights(16 * 16, 0.f);
    const KpuCameraGeometry geom{nullptr, nullptr, 0, 0, heights.data(), 16, 16, 1., 1.};
    KpuCameraScene *scene = kpu_camera_create(&geom);
    if (!scene)
    {
        std::fprintf(stderr, "kpu_camera_create failed\n");
        return false;
    }

    const KpuCameraPlan plan = makeValidPlan(false);
    KpuCameraShot *shot = nullptr;
    KpuCameraSchedule schedule{};
    const int status = kpu_camera_shot(scene, &plan, &shot, &schedule);
    if (status != 1 || !shot || schedule.probes != 128 || !(schedule.seconds >= plan.requested))
    {
        std::fprintf(stderr, "kpu_camera_shot failed: status=%d\n", status);
        kpu_camera_cut(shot);
        kpu_camera_release(scene);
        return false;
    }

    KpuCameraImage img{};
    const bool sampleOk = kpu_camera_sample(shot, 0., &img) == 1 &&
                          kpu_camera_sample(shot, 0.5 * schedule.seconds, &img) == 1 &&
                          kpu_camera_sample(shot, schedule.seconds, &img) == 1 &&
                          kpu_camera_sample(shot, -0.01, &img) == 0 &&
                          kpu_camera_sample(shot, schedule.seconds + 0.01, &img) == 0;
    kpu_camera_cut(shot);

    KpuCameraPlan badPlan = plan;
    badPlan.wxyz[0] = 2.0; // 非单位四元数
    KpuCameraShot *badShot = nullptr;
    const int badStatus = kpu_camera_shot(scene, &badPlan, &badShot, &schedule);
    kpu_camera_release(scene);

    if (!sampleOk || badStatus != -1 || badShot != nullptr)
    {
        std::fprintf(stderr, "kpu_camera_sample or rejection failed: sampleOk=%d badStatus=%d\n",
                     sampleOk ? 1 : 0, badStatus);
        return false;
    }
    return true;
}
} // namespace

int main()
{
    if (!verifyLogTurnIdentityAndMicroAngles())
    {
        return 1;
    }
    if (!verifyLogTurnHalfSpaceAndNearPi())
    {
        return 2;
    }
    if (!verifySquadScheduleAndSampling())
    {
        return 3;
    }
    if (!verifyCameraShotCApiAndRejection())
    {
        return 4;
    }
    std::puts("l168_motion_squad_verify: logTurn edge cases, Squad schedule/sampling, and C API pass");
    return 0;
}
