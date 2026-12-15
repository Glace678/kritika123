// 【模块职责】向自有姿态和服饰宿主提供确定拓扑的可选关节回正层。
// 【上游入口与下游输出】创建时读首帧和惯量；此后每步交付身体标记及实际力矩，宿主结束时释放。
// 【线程模型与不变量】每个对象单线程，未通过完整校核不消耗时间，不改变输出。
// 【安全修改指南（供人类与轻量 AI 阅读）】这是显示层，不可用来覆写权威角色、物理碰撞或网络状态。
#include "zenith_bridge.h"
#include "../zenith/physics/pose_response.hpp"
#include <memory>

struct KpuRig
{
    zenith::posture::Controller model;
};

extern "C" KpuRig *kpu_rig_create(const KpuRigConfig *config, const KpuRigPose *initial)
{
    if (!config || !initial)
    {
        return nullptr;
    }
    auto result = std::unique_ptr<KpuRig>(new (std::nothrow) KpuRig{});
    if (!result || !result->model.bind(*config, *initial))
    {
        return nullptr;
    }
    return result.release();
}

extern "C" int kpu_rig_step(KpuRig *rig, const KpuRigPose *pose, KpuRigFrame *out, uint32_t bytes)
{
    if (!rig || !pose || !out || bytes != sizeof(*out))
    {
        return -1;
    }
    return rig->model.step(*pose, *out);
}

extern "C" void kpu_rig_release(KpuRig *rig)
{
    delete rig;
}
