// 【模块职责】验证镜头臂指数曲线、碰墙解除、沿墙推离、时间步边界与两条不同的千帧走廊。
// 【上游入口与下游输出】一个本机可执行文件驱动实际相机 C ABI，曲线与几何距离独立计算。
// 【线程模型与不变量】逐帧顺序回放，不改场景；返回成功才允许更新 pose/frame。
// 【安全修改指南（供人类与轻量 AI 阅读）】不要用模拟 Navigator::step 取代 DLL，也不要放宽 0 穿墙或步长门。
#include "camera_contract_scene.hpp"
#include "camera_wall_checks.hpp"
#include "camera_time_checks.hpp"
#include <cmath>
#include <cstdio>

namespace
{
using namespace camera_contract;
using zenith::cinema::Arm;

bool near(double a, double b, double tol = 1.e-11)
{
    return std::isfinite(a) && std::isfinite(b) && std::abs(a - b) <= tol;
}

KpuCameraControl makeControl(double x, double z, double yaw, double length, double dt)
{
    KpuCameraControl c{};
    c.first[0] = x;
    c.first[1] = 1.5;
    c.first[2] = z;
    c.second[0] = x;
    c.second[1] = 1.5;
    c.second[2] = z;
    c.yaw = yaw;
    c.pitch = -0.15;
    c.length = length;
    c.minimum = 0.2;
    c.maximum = 10.0;
    c.fov_x = 1.2;
    c.aspect = 16.0 / 9.0;
    c.focus = 0.0;
    c.seconds = dt;
    c.air_height = 0.0;
    return c;
}

void verifySteadyCurves()
{
    const double dts[] = {1.0 / 60.0, 0.05, 0.1, 0.25};
    for (double dt : dts)
    {
        const Arm retract{4.0, 0.0};
        const Arm rInt = retract.integrate(1.0, dt);
        const Arm rRef = retract.advance(1.0, dt, 42.0);
        require(near(rInt.length, rRef.length) && near(rInt.velocity, rRef.velocity),
                "steady inward retraction must match 42 rad/s exactly");

        const Arm extend{1.0, 0.0};
        const Arm eInt = extend.integrate(4.0, dt);
        const Arm eRef = extend.advance(4.0, dt, 5.5);
        require(near(eInt.length, eRef.length) && near(eInt.velocity, eRef.velocity),
                "zero-velocity slow extension must match 5.5 rad/s exactly");
    }
}

void verifySemigroupAndHighSpeedBraking()
{
    const Arm cases[] = {
        {1.829, -37.8},   // error < 0, velocity < 0 (occlusion release)
        {3.5, -102.6},    // error > 0, velocity < -42 * error (crosses target inward)
        {3.0, -102.6},    // error == 0, velocity < 0
        {3.0, 12.0},      // error == 0, velocity > 0
        {2.0, 25.0},      // error < 0, velocity > -5.5 * error (crosses target outward)
    };
    for (const Arm &start : cases)
    {
        const double target = 3.0;
        const double t1 = 0.013;
        const double t2 = 0.087;
        const Arm one = start.integrate(target, t1 + t2);
        const Arm two = start.integrate(target, t1).integrate(target, t2);
        require(near(one.length, two.length, 1.e-10) && near(one.velocity, two.velocity, 1.e-9),
                "Arm::integrate must satisfy semigroup invariance across switching boundaries");
    }

    const Arm fastInward{1.8, -102.6};
    const double dts[] = {1.0 / 60.0, 0.067, 0.1, 0.15, 0.25};
    for (double dt : dts)
    {
        const Arm next = fastInward.integrate(1.7, dt);
        require(std::isfinite(next.length) && std::isfinite(next.velocity),
                "high-speed inward braking produced non-finite state");
        require(next.length > 0.002,
                "high-speed inward braking overshot below 0.002 m");
    }
}

void verifyOcclusionReleaseForDt(const Scene &scene, double releaseDt)
{
    KpuCameraPose pose{};
    KpuCameraFrame frame{};
    auto ctrl = makeControl(32.0, 32.0, 0.0, 4.0, 1.0 / 60.0);
    require(kpu_camera_step_ground_domain(scene.get(), &ctrl, &pose, &frame) == 1, "initial frame failed");

    // 3 frames (50 ms) transient occlusion at target = 0.5 m.
    ctrl.length = 0.5;
    for (int i = 0; i < 3; ++i)
    {
        const int st = kpu_camera_step_ground_domain(scene.get(), &ctrl, &pose, &frame);
        require(st == 1 && std::isfinite(pose.length) && pose.length > 0.002,
                "occlusion retraction frame failed");
    }

    // Release occlusion back to target = 4.0 m and step at releaseDt.
    ctrl.length = 4.0;
    ctrl.seconds = releaseDt;
    const int steps = releaseDt < 0.05 ? 120 : 40;
    double minLength = pose.length;
    for (int i = 0; i < steps; ++i)
    {
        const int st = kpu_camera_step_ground_domain(scene.get(), &ctrl, &pose, &frame);
        require(st == 1, "occlusion release deadlocked or failed");
        require(std::isfinite(pose.length) && std::isfinite(pose.velocity),
                "non-finite pose after occlusion release");
        require(pose.length > 1.15, "false fade threshold (< 1.15 m) triggered after release");
        require((frame.flags & 16) == 0, "unexpected fade flag set after release");
        minLength = std::min(minLength, pose.length);
    }
    require(minLength > 1.15 && pose.length > 3.5, "camera failed to recover smoothly to 4.0 m");
}

void verifyHighSpeedCrossTargetRelease(const Scene &scene)
{
    KpuCameraPose pose{};
    KpuCameraFrame frame{};
    auto ctrl = makeControl(32.0, 32.0, 0.0, 6.0, 1.0 / 60.0);
    require(kpu_camera_step_ground_domain(scene.get(), &ctrl, &pose, &frame) == 1, "initial 6m frame failed");

    // 1 frame sharp drop builds high inward velocity while still above 3.0 m.
    ctrl.length = 0.5;
    require(kpu_camera_step_ground_domain(scene.get(), &ctrl, &pose, &frame) == 1, "sharp drop frame failed");

    // Target rises to slightly below current arm length (error > 0, velocity << -42*error).
    ctrl.length = pose.length - 0.15;
    const double dts[] = {1.0 / 60.0, 0.067, 0.1, 0.25};
    for (double dt : dts)
    {
        KpuCameraPose p = pose;
        KpuCameraFrame f{};
        auto c = ctrl;
        c.seconds = dt;
        for (int i = 0; i < 30; ++i)
        {
            const int st = kpu_camera_step_ground_domain(scene.get(), &c, &p, &f);
            require(st == 1 && std::isfinite(p.length) && p.length > 1.15,
                    "high-speed target crossing failed or triggered false fade");
        }
    }
}

void verifyNarrowCorridorStress()
{
    // 2.4 m wide narrow corridor walls at x = 30.8 and x = 33.2.
    const auto scene = makeScene({{{30.5, 0., 10.}, {30.8, 5., 54.}},
                                  {{33.2, 0., 10.}, {33.5, 5., 54.}}}, 64);
    KpuCameraPose pose{};
    KpuCameraFrame frame{};
    for (int i = 0; i < 1000; ++i)
    {
        const double yaw = i * 0.05;
        const double x = 31.35 + 0.15 * std::sin(i * 0.03);
        const double z = 32.0 + 2.0 * std::sin(i * 0.01);
        const auto ctrl = makeControl(x, z, yaw, 4.0, 1.0 / 60.0);
        const int st = kpu_camera_step_ground_domain(scene.get(), &ctrl, &pose, &frame);
        require(st == 1, "narrow corridor 1000-frame rotation step failed");
        require(std::isfinite(pose.length) && pose.length >= 0.002,
                "narrow corridor arm length invalid");
        KpuCameraProbe hit{};
        require(kpu_camera_cast(scene.get(), frame.pivot, pose.eye, zenith::cinema::lensRadius, &hit) == 0,
                "narrow corridor wall penetration detected");
    }
}
} // namespace

// The nearest part of this triangle is its corner. Long travel cannot turn a true
// clearance into a contact; (3/32, 4/32, 5/32) is an exactly representable tangent.
static void verifyCornerClearance()
{
    const double vertices[]{0,0,0, 0,8,0, 0,0,8};
    const std::uint32_t triangle[]{0, 1, 2};
    const KpuCameraGeometry mesh{vertices, triangle, 3, 1, nullptr, 0, 0, 0, 0};
    camera_contract::Scene scene(kpu_camera_create(&mesh), kpu_camera_release);
    require(scene != nullptr, "corner scene");
    for (double distance : {2., 800000.})
    {
        for (double offset : {-1./1024, 0., 1./1024})
        {
            const double start[]{-distance, -3./32, -4./32-offset};
            const double end[]{distance, start[1], start[2]};
            KpuCameraProbe probe{};
            const int contact = kpu_camera_cast(scene.get(), start, end, 5./32, &probe);
            require(contact == int(offset <= 0), "corner clearance must not depend on travel distance");
            if (offset == 0)
            {
                require(near(probe.fraction, .5), "exact corner tangent occurs halfway");
            }
        }
    }
}

int main()
{
    verifyCornerClearance();
    verifySteadyCurves();
    verifySemigroupAndHighSpeedBraking();
    const auto flat = camera_contract::makeScene({}, 64);
    const double releaseDts[] = {1.0 / 60.0, 0.067, 0.1, 0.15, 0.25};
    for (double dt : releaseDts)
    {
        verifyOcclusionReleaseForDt(flat, dt);
    }
    verifyHighSpeedCrossTargetRelease(flat);
    verifyNarrowCorridorStress();
    std::printf("PASS: l168_camera_arm_verify (all steady, semigroup, occlusion-release, and 1000-frame corridor checks)\n");
    require(camera_contract::walls::verifyAll(), "wall steering and swept corridor geometry");
    require(camera_contract::timing::verifyGroundDomainRejection(), "time step and frame stability");
    require(camera_contract::timing::verifyReservedNanSafety(), "reserved camera clearance");
    return 0;
}
