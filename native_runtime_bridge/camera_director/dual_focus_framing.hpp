// 【模块职责】生成双焦点加权画幅、空气景别和主角网格的 8×8 透明度掩码。
// 【上游入口与下游输出】宿主提供一到两个世界坐标点，输出相机局部基、所需臂长和实际投影安全区间。
// 【线程模型与不变量】弧度制，+Y 向上；屏幕左上为 (0,0)，不以裁剪后的投影计算通过率。
// 【安全修改指南（供人类与轻量 AI 阅读）】缩臂与视角上限可能导致框外，请保留失败帧；淡出仅用于角色本身。
#pragma once
#include "geometry_tree.hpp"
#include <numbers>

namespace zenith::cinema
{
constexpr double radians = std::numbers::pi / 180.;
constexpr double lensRadius = .28;
constexpr double maxFitExpansionRate = 24.;

// 使用环面高斯密度的逐级去团簇和填空隙生成。每个整数秩只出现一次。
constexpr std::array<std::uint8_t, 64> ranks{
    58, 30, 15, 46, 39, 13, 25, 5,
    20, 41, 26, 63, 7, 52, 36, 48,
    10, 54, 1, 34, 19, 29, 2, 61,
    32, 24, 49, 14, 43, 57, 40, 17,
    45, 4, 38, 59, 6, 23, 8, 51,
    12, 62, 18, 27, 47, 53, 37, 28,
    22, 42, 35, 11, 31, 0, 16, 56,
    9, 50, 3, 55, 21, 60, 44, 33,
};

inline void fade(double length, KpuCameraFrame &out)
{
    const double x = std::clamp((length - .42) / .73, 0., 1.);
    out.opacity = x * x * (3 - 2 * x);
    out.fade_mask = 0;
    for (unsigned i = 0; i < ranks.size(); ++i)
    {
        if (64 * out.opacity >= ranks[i] + .5)
        {
            out.fade_mask |= std::uint64_t{1} << i;
        }
    }
    if (length < 1.15)
    {
        out.flags |= 16;
    }
}

struct View
{
    Vector forward;
    Vector right;
    Vector up;

    static View from(double yaw, double pitch)
    {
        const double x = std::sin(yaw);
        const double z = std::cos(yaw);
        const double raise = std::sin(pitch);
        const double flat = std::cos(pitch);
        const Vector forward{x * flat, raise, z * flat};
        const Vector right{z, 0, -x};
        return {forward, right, forward.cross(right)};
    }
};

struct Framing
{
    Vector first;
    Vector second;
    Vector pivot;
    double fov;
    double tanX;
    double tanY;
    double pitch;
    bool dual;

    static Framing from(const KpuCameraControl &input)
    {
        const auto a = read(input.first);
        const auto b = read(input.second);
        const Vector pivot = a + (b - a) * input.focus;
        const double air = std::clamp((input.air_height - 1.8) / 3., 0., 1.);
        const double fov = input.fov_x + air * 8 * radians;
        const double pitch = std::clamp(input.pitch + air * 5 * radians, -1.5, 1.5);
        const double tanX = std::tan(fov * .5);
        return {a, b, pivot, fov, tanX, tanX / input.aspect, pitch, input.focus > 0};
    }

    double needed(Vector point, const View &view) const
    {
        const Vector local = point - pivot;
        const double x = std::abs(local.dot(view.right)) / (.68 * tanX);
        const double y = std::abs(local.dot(view.up)) / (.64 * tanY);
        return std::max(x, y) - local.dot(view.forward);
    }

    double fit(const KpuCameraControl &input, const View &view) const
    {
        if (!dual)
        {
            return 0;
        }
        return std::clamp(std::max(needed(first, view), needed(second, view)), 0., input.maximum);
    }

    double length(const KpuCameraControl &input, const View &view, const KpuCameraPose &prior) const
    {
        if (!dual)
        {
            return input.length;
        }
        const Vector sep = first - second;
        const double perpendicular = std::hypot(sep.dot(view.right), sep.dot(view.up));
        const double preferred = input.length + perpendicular * .5 / tanX;
        const double required = fit(input, view);
        // 临界阻尼伸展的低频群时延为 2/ω。留 20% 斜率余量和四分之一基础臂长的构图余量，
        // 只预测正在增大的画幅，并按物理展开速率上限限幅，避免极小合法步长下微分爆炸。
        const double rawRate = prior.live && prior.fit > 0. ? (required - prior.fit) / input.seconds : 0.;
        const double rate = std::clamp(rawRate, 0., maxFitExpansionRate);
        const double lead = rate * (2.4 / 5.5);
        const double forecast = required + .25 * input.length + lead;
        return std::clamp(std::max(preferred, forecast), input.minimum, input.maximum);
    }

    bool project(Vector point, Vector eye, const View &view, double *xy) const
    {
        const Vector local = point - eye;
        const double z = local.dot(view.forward);
        if (z <= .01)
        {
            xy[0] = -1;
            xy[1] = -1;
            return false;
        }
        xy[0] = .5 + .5 * local.dot(view.right) / (z * tanX);
        xy[1] = .5 - .5 * local.dot(view.up) / (z * tanY);
        return xy[0] >= .16 && xy[0] <= .84 && xy[1] >= .18 && xy[1] <= .82;
    }

    void publish(const KpuCameraPose &pose, KpuCameraFrame &out) const
    {
        const Vector eye = read(pose.eye);
        const View view = View::from(pose.yaw, pose.pitch);
        write(out.pivot, pivot);
        write(out.forward, view.forward);
        out.fov_x = fov;
        const bool primary = project(first, eye, view, out.primary);
        const bool secondary = project(second, eye, view, out.secondary);
        if (primary && (!dual || secondary))
        {
            out.flags |= 8;
        }
        fade(pose.length, out);
    }
};
} // namespace zenith::cinema
