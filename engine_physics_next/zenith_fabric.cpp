// 【模块职责】提供自有角色的固定微步驱动和原子状态读取，不依赖完整场景或任一渲染后端。
// 【上游入口与下游输出】客户端和批处理输入 240Hz 骨骼标记，按屏幕节奏查询所需步数，返回当前世界网格。
// 【线程模型与不变量】每角色单写；仅创建时分配。渲染次数与物理时间分开计，拒绝跳过或重复的时间窗口。
// 【安全修改指南（供人类与轻量 AI 阅读）】上游必须提供该时刻的真实插值姿态；渲染帧末姿态不可重复填充整批。
#include "zenith_bridge.h"
#include "../zenith/physics/fabric_solver.hpp"
#include <memory>

struct KpuFabric
{
    zenith::fabric::Garment garment;
};

extern "C" KpuFabric *kpu_fabric_create(const KpuFabricPose *initial)
{
    if (!initial)
    {
        return nullptr;
    }
    auto value = std::unique_ptr<KpuFabric>(new (std::nothrow) KpuFabric{});
    if (!value || !value->garment.bind(*initial))
    {
        return nullptr;
    }
    return value.release();
}

extern "C" int kpu_fabric_due(const KpuFabric *model, uint64_t frame, uint32_t fps)
{
    if (!model || fps < 30 || fps > 240 || frame > uint64_t(fps) * 86400)
    {
        return -1;
    }
    const auto target = frame * KPU_FABRIC_HZ / fps;
    const auto current = model->garment.now.steps;
    if (target < current || target - current > 8)
    {
        return -1;
    }
    return int(target - current);
}

extern "C" int kpu_fabric_advance(KpuFabric *model, const KpuFabricPose *poses, uint32_t count)
{
    return model ? model->garment.advance(poses, count) : -1;
}

extern "C" int kpu_fabric_read(const KpuFabric *model, KpuFabricFrame *out, uint32_t bytes)
{
    if (!model || !out || bytes != sizeof(*out))
    {
        return 0;
    }
    model->garment.snapshot(*out);
    return 1;
}

extern "C" void kpu_fabric_release(KpuFabric *model)
{
    delete model;
}
