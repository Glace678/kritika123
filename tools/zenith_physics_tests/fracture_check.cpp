// 【模块职责】逐种子核验生产碎块的半边、双向邻接、Lloyd 质心残差和有向总体积。
// 【上游入口与下游输出】用真实 Fracture::split 作几何核，再调用标准房间入口核验运行期网格。
// 【线程模型与不变量】单进程串行；每个碎片都检查，不能以总和抵消漏掉反向面或极小碎块。
// 【安全修改指南（供人类与轻量 AI 阅读）】变更生成器、片数或几何精度后复跑，不缩小种子范围。
#include "fracture.hpp"
#include "ultra.h"
#include <iostream>
#include <iomanip>
#include <stdexcept>

namespace
{
void require(bool ok, const char *reason)
{
    if (!ok)
    {
        throw std::runtime_error(reason);
    }
}

void room()
{
    void *handle = kpu_create(6326);
    KpuShardView view{};
    require(handle && !kpu_shard(handle, 0, &view, sizeof(view)), "fragment present before fracture");
    for (int i = 0; i < 120 && !kpu_metric(handle, 13); ++i)
    {
        require(kpu_step(handle), "room failed");
    }
    require(kpu_metric(handle, 13) == ultra::F, "missing pieces");
    double volume = 0;
    for (int i = 0; i < ultra::F; ++i)
    {
        require(kpu_shard(handle, i, &view, sizeof(view)), "fragment export");
        require(view.neighbors && view.vertices >= 4 && view.faces == 2 * view.vertices - 4, "bad topology");
        volume += view.volume;
    }
    require(!kpu_shard(handle, ultra::F, &view, sizeof(view)), "invalid index");
    require(!kpu_shard(handle, 0, &view, sizeof(view) - 1), "short output");
    require(!kpu_shard(handle, 0, nullptr, sizeof(view)), "null output");
    require(std::abs(volume / (.96 * .96 * .96) - 1) < 1.e-5, "coupled room volume");
    std::cout << "\"room_tick\":" << kpu_metric(handle, 0) << ",\"room_volume\":" << volume << ",";
    kpu_release(handle);
}

void properties()
{
    double maxError = 0;
    double worstResidual = 0;
    int reduced = 0;
    int bonds = 0;
    for (unsigned seed = 1; seed <= 10000; ++seed)
    {
        ultra::Random rng{seed};
        ultra::Fracture scene;
        try
        {
            scene.split(rng);
        }
        catch (const char *reason)
        {
            std::cerr << "seed " << seed << ": " << reason << "\n";
            throw;
        }
        double volume = 0;
        for (const auto &piece : scene.pieces)
        {
            require(piece.neighbors && piece.t == 2 * piece.n - 4, "isolated or non-spherical cell");
            volume += piece.closedVolume();
        }
        bonds += scene.bonds;
        maxError = std::max(maxError, std::abs(volume / (.96 * .96 * .96) - 1));
        worstResidual = std::max(worstResidual, scene.residual[3] / scene.residual[0]);
        reduced += scene.residual[3] < scene.residual[0];
        auto &piece = scene.pieces[seed % ultra::F];
        std::swap(piece.triangles[0][0], piece.triangles[0][1]);
        require(piece.closedVolume() == 0, "reversed face accepted");
    }
    require(maxError < 1.e-5 && reduced == 10000, "fracture invariant");
    std::cout << "\"seeds\":10000,\"shards\":" << 10000 * ultra::F << ",\"bonds\":" << bonds << ",";
    std::cout << "\"reduced\":" << reduced << ",\"worst_residual_ratio\":" << worstResidual << ",";
    std::cout << "\"reversed_face_rejections\":10000,\"max_volume_error\":" << maxError;
}
} // namespace

int main()
{
    std::cout << std::setprecision(17) << "{";
    room();
    properties();
    std::cout << "}\n";
}
