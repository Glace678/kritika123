// 【模块职责】用相同的三角盒与可选高度网格构建公开相机 DLL 输入。
// 【上游入口与下游输出】镜头臂、沿墙和时间步契约从这里创建真实 KpuCameraScene。
// 【线程模型与不变量】场景复制输入网格；独占句柄按 create/release 配对，不在测试里复制相机步进。
// 【安全修改指南（供人类与轻量 AI 阅读）】盒面三角顺序影响等距选择；保留两条 1,000 帧走廊轨迹。
#pragma once
#include "zenith_bridge.h"
#include "whisker_spring_arm.hpp"
#include <array>
#include <cstdio>
#include <cstdlib>
#include <memory>
#include <vector>

namespace camera_contract
{
using zenith::cinema::Vector;
struct Box { double low[3]; double high[3]; };

inline void require(bool condition, const char *message)
{
    if (!condition) {
        std::fprintf(stderr, "FAIL: %s\n", message);
        std::exit(1);
    }
}

struct Geometry
{
    std::vector<double> vertices;
    std::vector<std::uint32_t> indices;
    std::vector<float> heights;
    std::uint32_t grid;

    Geometry(const std::vector<Box> &boxes, std::uint32_t size) : heights(size * size, 0.f), grid(size)
    {
        for (const auto &box : boxes) {
            const auto base = static_cast<std::uint32_t>(vertices.size() / 3);
            for (unsigned corner = 0; corner < 8; ++corner) {
                for (unsigned axis = 0; axis < 3; ++axis) {
                    vertices.push_back((corner & (1u << axis)) ? box.high[axis] : box.low[axis]);
                }
            }
            constexpr int faces[][4] = {{0,1,2,3}, {4,5,6,7}, {0,1,4,5},
                                         {2,3,6,7}, {0,2,4,6}, {1,3,5,7}};
            for (const auto &face : faces) {
                for (int i : {0, 1, 2, 1, 2, 3}) indices.push_back(base + face[i]);
            }
        }
    }

    KpuCameraGeometry view() const
    {
        return {vertices.data(), indices.data(), static_cast<std::uint32_t>(vertices.size() / 3),
                static_cast<std::uint32_t>(indices.size() / 3), heights.data(), grid, grid, 1., 1.};
    }
};

using Scene = std::unique_ptr<KpuCameraScene, decltype(&kpu_camera_release)>;
inline Scene makeScene(const std::vector<Box> &boxes, std::uint32_t grid = 0)
{
    Geometry geometry(boxes, grid);
    const auto input = geometry.view();
    Scene scene(kpu_camera_create(&input), kpu_camera_release);
    require(scene != nullptr, "public bridge could not open the camera fixture");
    return scene;
}
} // namespace camera_contract
