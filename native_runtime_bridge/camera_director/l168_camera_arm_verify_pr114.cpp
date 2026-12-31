// 【模块职责】独立复核 Navigator::steer() 沿墙导引叉积符号与 1,000 帧窄走廊零穿墙回归。
// 【上游入口与下游输出】直接调用 whisker_spring_arm.hpp，检验 +X/-X 墙推离、对称走廊、正撞跳过与窄角旋转。
// 【线程模型与不变量】单线程只读场景，独立线段-包围盒解析距离复核，镜头球半径 0.28 m 零穿墙。
// 【安全修改指南（供人类与轻量 AI 阅读）】g++ -O3 -std=c++20 -ffp-contract=off -fno-fast-math 编译运行。
#include "whisker_spring_arm.hpp"
#include <algorithm>
#include <array>
#include <cmath>
#include <cstdio>
#include <limits>
#include <vector>

namespace
{
using zenith::cinema::Framing;
using zenith::cinema::Navigator;
using zenith::cinema::Tree;
using zenith::cinema::Vector;

struct Box
{
    double low[3];
    double high[3];
};

struct Mesh
{
    std::vector<double> xyz;
    std::vector<std::uint32_t> tris;
};

void appendBox(Mesh &mesh, const Box &box)
{
    const auto base = static_cast<std::uint32_t>(mesh.xyz.size() / 3);
    for (int code = 0; code < 8; ++code)
    {
        for (int axis = 0; axis < 3; ++axis)
        {
            const bool upper = ((code >> axis) & 1) != 0;
            mesh.xyz.push_back(upper ? box.high[axis] : box.low[axis]);
        }
    }
    const int masks[3] = {1, 2, 4};
    for (int m : masks)
    {
        const int a = (m == 1) ? 2 : 1;
        const int b = (m == 4) ? 2 : 4;
        const std::uint32_t faces[2] = {base, base + static_cast<std::uint32_t>(m)};
        for (std::uint32_t f : faces)
        {
            mesh.tris.insert(mesh.tris.end(), {f, f + a, f + b, f + a, f + b, f + a + b});
        }
    }
}

bool buildTree(const std::vector<Box> &boxes, Tree &tree)
{
    Mesh mesh;
    for (const auto &box : boxes)
    {
        appendBox(mesh, box);
    }
    KpuCameraGeometry geom{};
    geom.xyz = mesh.xyz.data();
    geom.triangles = mesh.tris.data();
    geom.vertex_count = static_cast<std::uint32_t>(mesh.xyz.size() / 3);
    geom.face_count = static_cast<std::uint32_t>(mesh.tris.size() / 3);
    return tree.load(geom);
}

double intervalDistSq(const double s[3], const double r[3], const Box &box, double t0, double t1)
{
    const double mid = (t0 + t1) * .5;
    double curvature = 0.;
    double slope = 0.;
    int activeAxis[3] = {0, 0, 0};
    double offset[3] = {0., 0., 0.};
    for (int axis = 0; axis < 3; ++axis)
    {
        const double pos = s[axis] + r[axis] * mid;
        if (pos >= box.low[axis] && pos <= box.high[axis])
        {
            continue;
        }
        const double nearest = (pos < box.low[axis]) ? box.low[axis] : box.high[axis];
        activeAxis[axis] = 1;
        offset[axis] = s[axis] - nearest;
        curvature += r[axis] * r[axis];
        slope += offset[axis] * r[axis];
    }
    const double t = (curvature > 0.) ? std::clamp(-slope / curvature, t0, t1) : t0;
    double sum = 0.;
    for (int axis = 0; axis < 3; ++axis)
    {
        if (activeAxis[axis])
        {
            const double diff = offset[axis] + r[axis] * t;
            sum += diff * diff;
        }
    }
    return sum;
}

double segmentBoxDistSq(Vector start, Vector end, const Box &box)
{
    const double s[3] = {start.x, start.y, start.z};
    const double r[3] = {end.x - start.x, end.y - start.y, end.z - start.z};
    std::vector<double> times = {0., 1.};
    for (int axis = 0; axis < 3; ++axis)
    {
        if (std::abs(r[axis]) <= 1.e-16)
        {
            continue;
        }
        const double t0 = (box.low[axis] - s[axis]) / r[axis];
        const double t1 = (box.high[axis] - s[axis]) / r[axis];
        if (t0 > 0. && t0 < 1.)
        {
            times.push_back(t0);
        }
        if (t1 > 0. && t1 < 1.)
        {
            times.push_back(t1);
        }
    }
    std::sort(times.begin(), times.end());
    double best = std::numeric_limits<double>::infinity();
    for (std::size_t i = 0; i + 1 < times.size(); ++i)
    {
        best = std::min(best, intervalDistSq(s, r, box, times[i], times[i + 1]));
    }
    return best;
}

KpuCameraControl makeControl(double yaw, double length, double dt)
{
    KpuCameraControl ctrl{};
    ctrl.first[1] = 1.5;
    ctrl.yaw = yaw;
    ctrl.length = length;
    ctrl.minimum = .1;
    ctrl.maximum = 12.;
    ctrl.fov_x = 1.35;
    ctrl.aspect = 16. / 9.;
    ctrl.seconds = dt;
    return ctrl;
}

int runStep(const Tree &tree, const KpuCameraControl &ctrl, KpuCameraPose &pose, KpuCameraFrame &frame)
{
    KpuCameraPose next{};
    KpuCameraFrame out{};
    const Navigator nav{tree, Framing::from(ctrl), out, false};
    const int status = nav.step(ctrl, pose, next);
    if (status == 1)
    {
        pose = next;
        frame = out;
    }
    return status;
}

bool verifySideWall(double wallX, double expectedSign, const char *label)
{
    const Box wall = (wallX > 0.)
        ? Box{{wallX, -3., -8.}, {wallX + .15, 6., 4.}}
        : Box{{wallX - .15, -3., -8.}, {wallX, 6., 4.}};
    Tree tree;
    if (!buildTree({wall}, tree))
    {
        return false;
    }
    KpuCameraControl ctrl = makeControl(0., 4.0, 1. / 60.);
    KpuCameraPose pose{};
    KpuCameraFrame frame{};
    double firstAvoidance = 0.;
    double minLength = 1.e9;
    for (int step = 0; step < 60; ++step)
    {
        if (runStep(tree, ctrl, pose, frame) != 1)
        {
            std::fprintf(stderr, "[FAIL] %s step %d rejected\n", label, step);
            return false;
        }
        if (step == 0)
        {
            firstAvoidance = frame.avoidance;
        }
        minLength = std::min(minLength, pose.length);
        // 保持与真实追尾一致：用户不额外转视角，仅观察沿墙导引对机位的推离。
        ctrl.yaw = pose.yaw;
    }
    const bool signOk = (firstAvoidance * expectedSign) > 1.e-3;
    const bool awayOk = (pose.eye[0] * (-expectedSign)) > 0.05;
    const bool armOk = minLength > 3.5;
    const bool ok = signOk && awayOk && armOk;
    std::printf("[%s] %s: avoid0=%.6f eye.x=%.6f yaw=%.6f minLen=%.5f\n",
                ok ? "PASS" : "FAIL", label, firstAvoidance, pose.eye[0], pose.yaw, minLength);
    return ok;
}

bool verifySymmetricCorridor()
{
    const std::vector<Box> walls = {
        {{.60, -3., -8.}, {.75, 6., 4.}},
        {{-.75, -3., -8.}, {-.60, 6., 4.}},
    };
    Tree tree;
    if (!buildTree(walls, tree))
    {
        return false;
    }
    KpuCameraControl ctrl = makeControl(0., 4.0, 1. / 60.);
    KpuCameraPose pose{};
    KpuCameraFrame frame{};
    double maxAvoid = 0.;
    int signFlips = 0;
    double prevAvoid = 0.;
    for (int step = 0; step < 120; ++step)
    {
        if (runStep(tree, ctrl, pose, frame) != 1)
        {
            std::fprintf(stderr, "[FAIL] symmetric corridor step %d rejected\n", step);
            return false;
        }
        maxAvoid = std::max(maxAvoid, std::abs(frame.avoidance));
        if (step > 0 && prevAvoid * frame.avoidance < -1.e-6)
        {
            ++signFlips;
        }
        prevAvoid = frame.avoidance;
    }
    const bool ok = maxAvoid < 0.35 && signFlips <= 4 && std::abs(pose.eye[0]) < 0.32;
    std::printf("[%s] symmetric_corridor: maxAvoid=%.6f signFlips=%d eye.x=%.6f\n",
                ok ? "PASS" : "FAIL", maxAvoid, signFlips, pose.eye[0]);
    return ok;
}

bool verifyBackWallSkip()
{
    const Box backWall{{-6., -3., -1.35}, {6., 6., -1.20}};
    Tree tree;
    if (!buildTree({backWall}, tree))
    {
        return false;
    }
    const KpuCameraControl ctrl = makeControl(0., 4.0, 1. / 60.);
    KpuCameraPose pose{};
    KpuCameraFrame frame{};
    if (runStep(tree, ctrl, pose, frame) != 1)
    {
        std::fprintf(stderr, "[FAIL] back wall step rejected\n");
        return false;
    }
    const bool noSteer = std::abs(frame.avoidance) < 1.e-12;
    const bool limited = (frame.flags & 1u) != 0 && pose.length < 1.20;
    const bool ok = noSteer && limited;
    std::printf("[%s] back_wall_skip: avoid=%.6e flags=%u len=%.5f\n",
                ok ? "PASS" : "FAIL", frame.avoidance, frame.flags, pose.length);
    return ok;
}

double frameMinBoxDistance(Vector pivot, Vector eye, bool hasPrior, Vector prior, const std::vector<Box> &boxes)
{
    double frameMin = std::numeric_limits<double>::infinity();
    for (const auto &box : boxes)
    {
        frameMin = std::min(frameMin, std::sqrt(segmentBoxDistSq(pivot, eye, box)));
        if (hasPrior)
        {
            frameMin = std::min(frameMin, std::sqrt(segmentBoxDistSq(prior, eye, box)));
        }
    }
    return frameMin;
}

bool verifyCorridorThousandFrames()
{
    const std::vector<Box> corridor = {
        {{.60, -3., -8.}, {.75, 6., 8.}},
        {{-.75, -3., -8.}, {-.60, 6., 8.}},
        {{-6., -3., -4.20}, {6., 6., -4.05}},
    };
    Tree tree;
    if (!buildTree(corridor, tree))
    {
        return false;
    }
    KpuCameraControl ctrl = makeControl(0., 4.0, 1. / 60.);
    KpuCameraPose pose{};
    KpuCameraFrame frame{};
    double minDist = std::numeric_limits<double>::infinity();
    int breaches = 0;
    int hardClips = 0;
    const Vector pivot{ctrl.first[0], ctrl.first[1], ctrl.first[2]};
    for (int step = 0; step < 1000; ++step)
    {
        const bool hadPrior = pose.live != 0;
        const Vector prior{pose.eye[0], pose.eye[1], pose.eye[2]};
        ctrl.yaw += 2.4 * ctrl.seconds;
        if (runStep(tree, ctrl, pose, frame) != 1)
        {
            std::fprintf(stderr, "[FAIL] corridor_1000 step %d rejected\n", step);
            return false;
        }
        hardClips += ((frame.flags & 4u) != 0) ? 1 : 0;
        const Vector eye{pose.eye[0], pose.eye[1], pose.eye[2]};
        const double d = frameMinBoxDistance(pivot, eye, hadPrior, prior, corridor);
        minDist = std::min(minDist, d);
        breaches += (d < zenith::cinema::lensRadius - 1.e-9) ? 1 : 0;
    }
    const bool ok = breaches == 0 && hardClips == 0 && minDist >= zenith::cinema::lensRadius - 1.e-9;
    std::printf("[%s] corridor_1000: breaches=%d hardClips=%d minDist=%.6f\n",
                ok ? "PASS" : "FAIL", breaches, hardClips, minDist);
    return ok;
}
} // namespace

int main()
{
    const bool rightOk = verifySideWall(0.60, 1.0, "plus_x_wall");
    const bool leftOk = verifySideWall(-0.60, -1.0, "minus_x_wall");
    const bool symOk = verifySymmetricCorridor();
    const bool backOk = verifyBackWallSkip();
    const bool corridorOk = verifyCorridorThousandFrames();
    return (rightOk && leftOk && symOk && backOk && corridorOk) ? 0 : 1;
}
