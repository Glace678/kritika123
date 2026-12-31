// 岁差很小的时间步不能污染上一帧；同时核验公开 DLL 的位姿与内部余量计算。
#pragma once
#include "camera_contract_scene.hpp"
#include <cmath>
#include <cstring>
#include <limits>

namespace camera_contract::timing
{
KpuCameraControl makeControl(double seconds, double pivotX = 8., double pivotY = 1.5, double pivotZ = 8.)
{
    return KpuCameraControl{
        {pivotX, pivotY, pivotZ},
        {pivotX, pivotY, pivotZ},
        0.,
        -0.1,
        4.,
        0.2,
        10.,
        1.35,
        16. / 9.,
        0.,
        seconds,
        0.,
    };
}

bool assertRejectedUnchanged(const KpuCameraScene *scene, const KpuCameraControl &base,
                             const KpuCameraPose &initialPose, double badDt)
{
    KpuCameraControl control = base;
    control.seconds = badDt;
    KpuCameraPose pose = initialPose;
    KpuCameraFrame frame{};
    frame.limit = 123.456;
    const KpuCameraFrame originalFrame = frame;
    const int status = kpu_camera_step_ground_domain(scene, &control, &pose, &frame);
    if (status != -1)
    {
        std::fprintf(stderr, "expected status -1 for dt=%.17g, got %d\n", badDt, status);
        return false;
    }
    if (std::memcmp(&pose, &initialPose, sizeof(pose)) != 0)
    {
        std::fprintf(stderr, "pose was modified on rejected dt=%.17g\n", badDt);
        return false;
    }
    if (std::memcmp(&frame, &originalFrame, sizeof(frame)) != 0)
    {
        std::fprintf(stderr, "frame was modified on rejected dt=%.17g\n", badDt);
        return false;
    }
    return true;
}

bool verifyGroundDomainRejection()
{
    const auto scene = makeScene({}, 16);

    KpuCameraPose pose{};
    KpuCameraFrame frame{};
    const KpuCameraControl seedControl = makeControl(1. / 60.);
    bool ok = kpu_camera_step_ground_domain(scene.get(), &seedControl, &pose, &frame) == 1
        && pose.live == 1 && frame.limit > 3.9;

    const std::array<double, 7> badSteps{
        1.e-310,
        1.e-200,
        std::nextafter(1.e-6, 0.),
        0.,
        -1.e-6,
        std::numeric_limits<double>::quiet_NaN(),
        std::numeric_limits<double>::infinity(),
    };
    const KpuCameraPose freshPose{};
    for (double dt : badSteps)
    {
        ok = ok && assertRejectedUnchanged(scene.get(), seedControl, pose, dt);
        ok = ok && assertRejectedUnchanged(scene.get(), seedControl, freshPose, dt);
    }

    for (double goodDt : {1.e-6, 0.25})
    {
        KpuCameraControl validControl = makeControl(goodDt);
        KpuCameraPose stepPose = pose;
        KpuCameraFrame stepFrame{};
        const int status = kpu_camera_step_ground_domain(scene.get(), &validControl, &stepPose, &stepFrame);
        if (status != 1 || !(stepFrame.limit > 3.9))
        {
            std::fprintf(stderr, "valid dt=%.17g failed: status=%d limit=%.17g\n",
                         goodDt, status, stepFrame.limit);
            ok = false;
        }
    }

    return ok;
}

bool verifyReservedNanSafety()
{
    using namespace zenith::cinema;
    const Geometry geometry({}, 16);
    const auto geom = geometry.view();
    Tree tree;
    if (!tree.load(geom))
    {
        std::fprintf(stderr, "failed to load zenith::cinema::Tree\n");
        return false;
    }

    const KpuCameraControl control = makeControl(1. / 60.);
    const Framing layout = Framing::from(control);
    const double yaw = 0.;
    const double pitch = layout.pitch;
    const View view = View::from(yaw, pitch);
    const double expectedLimit = 4.;

    KpuCameraFrame out{};
    out.desired = expectedLimit;
    out.limit = expectedLimit;

    KpuCameraPose stationaryPose{};
    stationaryPose.live = 1;
    stationaryPose.yaw = yaw;
    stationaryPose.pitch = pitch;
    stationaryPose.length = expectedLimit;
    write(stationaryPose.eye, layout.pivot - view.forward * expectedLimit);

    const Navigator nav{tree, layout, out, true};

    // dt = 1e-310 且 motion = (0,0,0) 时 dt*dt 下溢为 0，0/0 产生 NaN，必须安全返回 out.limit。
    const double subnormalNan = nav.reserved(stationaryPose, yaw, pitch, 1.e-310);
    if (!(subnormalNan == expectedLimit))
    {
        std::fprintf(stderr, "reserved(1e-310, stationary) returned %.17g, expected %.17g\n",
                     subnormalNan, expectedLimit);
        return false;
    }

    const double zeroNan = nav.reserved(stationaryPose, yaw, pitch, 0.);
    const double directNan = nav.reserved(stationaryPose, yaw, pitch, std::numeric_limits<double>::quiet_NaN());
    if (!(zeroNan == expectedLimit) || !(directNan == expectedLimit))
    {
        std::fprintf(stderr, "reserved(0/NaN) failed: zero=%.17g nan=%.17g\n", zeroNan, directNan);
        return false;
    }

    // 移动锚点配合亚正规 dt 产生 +Inf，也必须安全返回 out.limit。
    KpuCameraPose movedPose = stationaryPose;
    movedPose.eye[0] -= 0.05;
    const double infSpeed = nav.reserved(movedPose, yaw, pitch, 1.e-310);
    if (!(infSpeed == expectedLimit))
    {
        std::fprintf(stderr, "reserved(1e-310, moving) returned %.17g, expected %.17g\n",
                     infSpeed, expectedLimit);
        return false;
    }

    // 常规步长下的正常移动应返回有限且合法的净空。
    const double normalMove = nav.reserved(movedPose, yaw, pitch, 1. / 60.);
    if (!(normalMove >= .002 && normalMove <= expectedLimit))
    {
        std::fprintf(stderr, "reserved(1/60, moving) returned invalid %.17g\n", normalMove);
        return false;
    }

    return true;
}
} // namespace camera_contract::timing
