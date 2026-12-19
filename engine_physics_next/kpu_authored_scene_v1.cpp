// 【模块职责】发布独立原创场景 C 接口，不链接其余房间入口。
// 【上游入口与下游输出】校验全部描述，提交接触与实际世界空间碎片。
// 【线程模型与不变量】调用局部状态，失败不写任一输出。
// 【安全修改指南】禁止将此接口直连客户端报文；上层必须拥有输入和缓冲区。
#include "scene_swing_authored.hpp"

int kpu_authored_scene_v1(const KpuAuthoredGeometry *geometry, const KpuAuthoredJoint *rig,
    uint32_t joints, const KpuAuthoredControl *steps, uint32_t count,
    KpuAuthoredHit *hits, KpuAuthoredShard *shards)
{
    using namespace ultra::authored;
    static_assert(ultra::F == KPU_AUTHORED_SHARDS);
    if (!geometry || !rig || !joints || joints > KPU_AUTHORED_JOINTS ||
        !steps || !count || count > KPU_AUTHORED_STEPS || !hits || !shards)
    {
        return -1;
    }
    Scene scene(*geometry);
    if (!scene.bind(*geometry, rig, joints) || !controlsValid(steps, count))
    {
        return -1;
    }
    ultra::Random random{geometry->seed};
    std::array<KpuAuthoredHit, KPU_AUTHORED_STEPS> frames{};
    try
    {
        for (uint32_t i = 0; i < count; ++i)
        {
            frames[i] = scene.advance(steps[i], rig, joints, random);
        }
    }
    catch (const char *)
    {
        return -2;
    }
    scene.exportShards(shards);
    std::copy_n(frames.data(), count, hits);
    return 0;
}
