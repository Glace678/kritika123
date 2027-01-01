// 【模块职责】验证双焦点前瞻扩张速率上限在常规 60Hz 分离、顿帧微步长与边界条件下的回归不变量。
// 【上游入口与下游输出】直接调用 whisker_spring_arm.hpp 与 dual_focus_framing.hpp，校验 desired、触须探针与臂长连续性。
// 【线程模型与不变量】单线程确定性验证；保持 -fno-fast-math，不伪造位姿，正常分离曲线零偏差且极小 dt 不撞顶。
// 【安全修改指南（供人类与轻量 AI 阅读）】构建命令：g++ -O2 -std=c++20 -Wall -Wextra -Werror -ffp-contract=off -fno-fast-math -fno-associative-math -fsanitize=address,undefined -Iengine_physics_next native_runtime_bridge/camera_director/l168_dual_focus_dt_verify.cpp -o /tmp/l168_dual_focus_dt_verify && /tmp/l168_dual_focus_dt_verify
#include "whisker_spring_arm.hpp"
#include <algorithm>
#include <cmath>
#include <cstdio>
#include <cstdlib>
#include <vector>

namespace
{
using zenith::cinema::Framing;
using zenith::cinema::Navigator;
using zenith::cinema::Tree;
using zenith::cinema::View;
using zenith::cinema::maxFitExpansionRate;

constexpr std::uint32_t kGridSize = 64;
constexpr double kLeadScale = 2.4 / 5.5;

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

KpuCameraGeometry makeFlatGround(std::vector<float> &heights)
{
    heights.assign(kGridSize * kGridSize, 0.f);
    return KpuCameraGeometry{
        nullptr, nullptr, 0, 0, heights.data(), kGridSize, kGridSize, 1., 1.,
    };
}

KpuCameraControl makeDualControl(double firstX, double secondX, double seconds, double focus = 0.3)
{
    return KpuCameraControl{
        {firstX, 1.5, 32.},
        {secondX, 1.5, 32.},
        0.,
        -0.1,
        6.,
        0.5,
        24.,
        1.35,
        16. / 9.,
        focus,
        seconds,
        0.,
    };
}

KpuCameraPose seedDualScene(const Tree &tree, KpuCameraFrame &seedFrame)
{
    KpuCameraPose pose{};
    const KpuCameraControl seedControl = makeDualControl(28., 32., 1. / 60.);
    const int status = stepGroundDomain(tree, seedControl, pose, seedFrame);
    require(status == 1 && pose.live == 1 && pose.fit > 0., "seed dual-focus frame failed");
    return pose;
}

void verifyNormal60HzSeparation(const Tree &tree)
{
    KpuCameraFrame seedFrame{};
    KpuCameraPose pose = seedDualScene(tree, seedFrame);
    const KpuCameraPose prior = pose;

    const KpuCameraControl nextControl = makeDualControl(28., 32.05, 1. / 60.);
    KpuCameraFrame frame{};
    const int status = stepGroundDomain(tree, nextControl, pose, frame);
    require(status == 1, "60Hz dual-focus step failed");

    const Framing layout = Framing::from(nextControl);
    const View planned = View::from(pose.yaw, pose.pitch);
    const double required = layout.fit(nextControl, planned);
    const double rawRate = (required - prior.fit) / nextControl.seconds;
    require(rawRate > 0. && rawRate < maxFitExpansionRate, "60Hz separation rate must stay below cap");

    const double sep = std::abs(nextControl.first[0] - nextControl.second[0]);
    const double preferred = nextControl.length + sep * .5 / layout.tanX;
    const double uncappedForecast = required + .25 * nextControl.length + rawRate * kLeadScale;
    const double expectedDesired = std::clamp(std::max(preferred, uncappedForecast),
                                              nextControl.minimum, nextControl.maximum);
    require(near(frame.desired, expectedDesired, 1.e-10),
            "60Hz normal separation desired arm length diverged from uncapped curve");
}

void verifyMicroStepCapped(const Tree &tree, double dt, double dx, const char *label)
{
    KpuCameraFrame seedFrame{};
    KpuCameraPose pose = seedDualScene(tree, seedFrame);
    const KpuCameraPose prior = pose;

    const KpuCameraControl microControl = makeDualControl(28., 32. + dx, dt);
    KpuCameraFrame frame{};
    const int status = stepGroundDomain(tree, microControl, pose, frame);
    require(status == 1, label);

    const Framing layout = Framing::from(microControl);
    const View planned = View::from(pose.yaw, pose.pitch);
    const double required = layout.fit(microControl, planned);
    const double rawRate = (required - prior.fit) / dt;
    require(rawRate > maxFitExpansionRate, "test case must exceed physical expansion rate cap");

    const double uncappedForecast = required + .25 * microControl.length + rawRate * kLeadScale;
    require(uncappedForecast > microControl.maximum, "uncapped forecast should have slammed into maximum");

    const double cappedForecast = required + .25 * microControl.length + maxFitExpansionRate * kLeadScale;
    require(frame.desired < microControl.maximum - 1.0, "capped desired arm length must not slam into maximum");
    require(near(frame.desired, cappedForecast, 1.e-10), "desired arm length must match capped forecast");

    const double armJump = std::abs(pose.length - prior.length);
    require(std::isfinite(pose.length) && armJump < 0.05, "arm length must transition smoothly across micro-step");

    for (double whisker : frame.whiskers)
    {
        require(std::isfinite(whisker) && whisker <= frame.desired + 1.e-6,
                "whisker probe length must stay bounded by capped goal");
    }
}

void verifyEdgeCases(const Tree &tree)
{
    // 1. 首帧 (!prior.live) 与 prior.fit == 0 均保持 rate = 0。
    const KpuCameraControl dualControl = makeDualControl(28., 32., 1.e-6);
    const Framing dualLayout = Framing::from(dualControl);
    const View view = View::from(0., dualLayout.pitch);
    const double required = dualLayout.fit(dualControl, view);
    const double preferred = dualControl.length + 4. * .5 / dualLayout.tanX;
    const double expectedZeroLead = std::max(preferred, required + .25 * dualControl.length);

    KpuCameraPose freshPose{};
    require(near(dualLayout.length(dualControl, view, freshPose), expectedZeroLead),
            "first frame (!prior.live) must keep rate = 0");

    KpuCameraPose zeroFitPose{};
    zeroFitPose.live = 1;
    zeroFitPose.fit = 0.;
    require(near(dualLayout.length(dualControl, view, zeroFitPose), expectedZeroLead),
            "prior.fit == 0 must keep rate = 0");

    // 2. 单焦点模式 (!dual) 完全不进入双焦点预测分支。
    const KpuCameraControl singleControl = makeDualControl(28., 32., 1.e-6, 0.);
    const Framing singleLayout = Framing::from(singleControl);
    KpuCameraPose livePose{};
    livePose.live = 1;
    livePose.fit = 1.;
    require(near(singleLayout.length(singleControl, view, livePose), singleControl.length),
            "single-focus mode must return input.length");

    // 3. 两人靠拢 (required < prior.fit) 时负斜率被钳制为 0，无负前瞻。
    KpuCameraPose widerPose{};
    widerPose.live = 1;
    widerPose.fit = required + 2.;
    require(near(dualLayout.length(dualControl, view, widerPose), expectedZeroLead),
            "shrinking separation must clamp negative rate to 0");

    // 4. 瞬间传送大距离分开时，required 仍直接主导目标臂长，不丢失双人入框能力。
    KpuCameraFrame seedFrame{};
    KpuCameraPose pose = seedDualScene(tree, seedFrame);
    const KpuCameraControl teleportControl = makeDualControl(20., 40., 1. / 60.);
    KpuCameraFrame teleportFrame{};
    const int status = stepGroundDomain(tree, teleportControl, pose, teleportFrame);
    require(status == 1, "teleport separation step failed");
    const Framing teleportLayout = Framing::from(teleportControl);
    const double teleportRequired = teleportLayout.fit(teleportControl, View::from(pose.yaw, pose.pitch));
    const double minExpected = std::min(teleportControl.maximum,
                                        teleportRequired + .25 * teleportControl.length);
    require(teleportFrame.desired >= minExpected - 1.e-10,
            "teleport separation must preserve required-driven framing");
}
} // namespace

int main()
{
    std::vector<float> heights;
    const KpuCameraGeometry geom = makeFlatGround(heights);
    Tree tree;
    require(tree.load(geom), "failed to load flat ground tree");

    verifyNormal60HzSeparation(tree);
    verifyMicroStepCapped(tree, 1.e-4, 0.005, "stutter dt=1e-4s dx=5mm step failed");
    verifyMicroStepCapped(tree, 1.e-6, 0.0001, "min dt=1e-6s dx=0.1mm step failed");
    verifyEdgeCases(tree);

    std::puts("PASS: l168_dual_focus_dt_verify (60Hz parity, dt=1e-4s/1e-6s cap, and edge cases)");
    return 0;
}
