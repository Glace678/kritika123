// 【模块职责】验证 Arm::integrate 向内高频制动分段与开阔平地瞬时遮挡解除零死锁回归。
// 【上游入口与下游输出】直接调用 whisker_spring_arm.hpp 的闭式积分器与闭域地面相机步进，输出断言结果。
// 【线程模型与不变量】单线程确定性验证；保持 -fno-fast-math，不伪造位姿或清零速度。
// 【安全修改指南（供人类与轻量 AI 阅读）】用 g++ -std=c++20 -O2 -fno-fast-math -fsanitize=address,undefined 编译运行。
#include "whisker_spring_arm.hpp"
#include <array>
#include <cmath>
#include <cstdio>
#include <cstdlib>
#include <vector>

namespace
{
using zenith::cinema::Arm;
using zenith::cinema::Framing;
using zenith::cinema::Navigator;
using zenith::cinema::Tree;
using zenith::cinema::Vector;

void require(bool condition, const char *message)
{
    if (!condition)
    {
        std::fprintf(stderr, "FAIL: %s\n", message);
        std::exit(1);
    }
}

bool near(double a, double b, double tol = 1.e-11)
{
    return std::isfinite(a) && std::isfinite(b) && std::abs(a - b) <= tol;
}

int stepGroundDomain(const Tree &tree, const KpuCameraControl &control,
                     KpuCameraPose &pose, KpuCameraFrame &frame)
{
    if (!zenith::cinema::admissible(control, pose))
    {
        return -1;
    }
    KpuCameraPose next{};
    KpuCameraFrame output{};
    const Navigator camera{tree, Framing::from(control), output, true};
    const int status = camera.step(control, pose, next);
    if (status == 1)
    {
        pose = next;
        frame = output;
    }
    return status;
}

void appendBox(const std::array<double, 6> &b, std::vector<double> &v, std::vector<uint32_t> &idx)
{
    const auto base = static_cast<uint32_t>(v.size() / 3);
    for (int i = 0; i < 8; ++i)
    {
        for (int axis = 0; axis < 3; ++axis)
        {
            v.push_back(b[2 * axis + ((i >> axis) & 1)]);
        }
    }
    constexpr int face[6][4] = {{0, 1, 2, 3}, {4, 5, 6, 7}, {0, 1, 4, 5},
                                {2, 3, 6, 7}, {0, 2, 4, 6}, {1, 3, 5, 7}};
    for (const auto &f : face)
    {
        for (int k : {0, 1, 2, 1, 2, 3})
        {
            idx.push_back(base + f[k]);
        }
    }
}

Tree makeFlatGround(const std::vector<std::array<double, 6>> &boxes)
{
    std::vector<double> verts;
    std::vector<uint32_t> indices;
    for (const auto &b : boxes)
    {
        appendBox(b, verts, indices);
    }
    std::vector<float> heights(64 * 64, 0.0f);
    KpuCameraGeometry geom{verts.empty() ? nullptr : verts.data(),
                           indices.empty() ? nullptr : indices.data(),
                           static_cast<uint32_t>(verts.size() / 3),
                           static_cast<uint32_t>(indices.size() / 3),
                           heights.data(),
                           64,
                           64,
                           1.0,
                           1.0};
    Tree tree;
    require(tree.load(geom), "failed to load 64x64 flat ground tree");
    return tree;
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

void verifyOcclusionReleaseForDt(const Tree &tree, double releaseDt)
{
    KpuCameraPose pose{};
    KpuCameraFrame frame{};
    auto ctrl = makeControl(32.0, 32.0, 0.0, 4.0, 1.0 / 60.0);
    require(stepGroundDomain(tree, ctrl, pose, frame) == 1, "initial frame failed");

    // 3 frames (50 ms) transient occlusion at target = 0.5 m.
    ctrl.length = 0.5;
    for (int i = 0; i < 3; ++i)
    {
        const int st = stepGroundDomain(tree, ctrl, pose, frame);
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
        const int st = stepGroundDomain(tree, ctrl, pose, frame);
        require(st == 1, "occlusion release deadlocked or failed");
        require(std::isfinite(pose.length) && std::isfinite(pose.velocity),
                "non-finite pose after occlusion release");
        require(pose.length > 1.15, "false fade threshold (< 1.15 m) triggered after release");
        require((frame.flags & 16) == 0, "unexpected fade flag set after release");
        minLength = std::min(minLength, pose.length);
    }
    require(minLength > 1.15 && pose.length > 3.5, "camera failed to recover smoothly to 4.0 m");
}

void verifyHighSpeedCrossTargetRelease(const Tree &tree)
{
    KpuCameraPose pose{};
    KpuCameraFrame frame{};
    auto ctrl = makeControl(32.0, 32.0, 0.0, 6.0, 1.0 / 60.0);
    require(stepGroundDomain(tree, ctrl, pose, frame) == 1, "initial 6m frame failed");

    // 1 frame sharp drop builds high inward velocity while still above 3.0 m.
    ctrl.length = 0.5;
    require(stepGroundDomain(tree, ctrl, pose, frame) == 1, "sharp drop frame failed");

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
            const int st = stepGroundDomain(tree, c, p, f);
            require(st == 1 && std::isfinite(p.length) && p.length > 1.15,
                    "high-speed target crossing failed or triggered false fade");
        }
    }
}

void verifyNarrowCorridorStress()
{
    // 2.4 m wide narrow corridor walls at x = 30.8 and x = 33.2.
    const std::vector<std::array<double, 6>> walls = {
        {30.5, 30.8, 0.0, 5.0, 10.0, 54.0},
        {33.2, 33.5, 0.0, 5.0, 10.0, 54.0},
    };
    const Tree tree = makeFlatGround(walls);
    KpuCameraPose pose{};
    KpuCameraFrame frame{};
    for (int i = 0; i < 1000; ++i)
    {
        const double yaw = i * 0.05;
        const double x = 31.35 + 0.15 * std::sin(i * 0.03);
        const double z = 32.0 + 2.0 * std::sin(i * 0.01);
        const auto ctrl = makeControl(x, z, yaw, 4.0, 1.0 / 60.0);
        const int st = stepGroundDomain(tree, ctrl, pose, frame);
        require(st == 1, "narrow corridor 1000-frame rotation step failed");
        require(std::isfinite(pose.length) && pose.length >= 0.002,
                "narrow corridor arm length invalid");
        const Vector eye{pose.eye[0], pose.eye[1], pose.eye[2]};
        const Vector pivot{frame.pivot[0], frame.pivot[1], frame.pivot[2]};
        const auto check = tree.cast({pivot, eye - pivot, zenith::cinema::lensRadius});
        require(check.face == zenith::cinema::none, "narrow corridor wall penetration detected");
    }
}
} // namespace

int main()
{
    verifySteadyCurves();
    verifySemigroupAndHighSpeedBraking();
    const Tree flat = makeFlatGround({});
    const double releaseDts[] = {1.0 / 60.0, 0.067, 0.1, 0.15, 0.25};
    for (double dt : releaseDts)
    {
        verifyOcclusionReleaseForDt(flat, dt);
    }
    verifyHighSpeedCrossTargetRelease(flat);
    verifyNarrowCorridorStress();
    std::printf("PASS: l168_camera_arm_verify (all steady, semigroup, occlusion-release, and 1000-frame corridor checks)\n");
    return 0;
}
