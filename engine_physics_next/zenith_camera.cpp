// 【模块职责】将三角场景、镜头球查询、视角控制和近距遮罩接入本机 C 相机桥。
// 【上游入口与下游输出】显式创建只读场景，逐帧提交主次关注点并取回可发布位姿；卸载时配对释放。
// 【线程模型与不变量】局部相机状态只在成功帧提交。调用方持有场景句柄，最后一次查询后才释放。
// 【安全修改指南（供人类与轻量 AI 阅读）】新增视口字段要核对 C 成员布局及脚本侧偏移，不能复用旧尺寸。
#include "zenith_bridge.h"
#include "../native_runtime_bridge/camera_director/whisker_spring_arm.hpp"
#include "../native_runtime_bridge/camera_director/motion_squad.hpp"
#include <memory>

struct KpuCameraScene
{
    zenith::cinema::Tree tree;
};

extern "C" KpuCameraScene *kpu_camera_create(const KpuCameraGeometry *geometry)
{
    if (!geometry)
    {
        return nullptr;
    }
    try
    {
        auto scene = std::make_unique<KpuCameraScene>();
        if (scene->tree.load(*geometry))
        {
            return scene.release();
        }
    }
    catch (const std::bad_alloc &)
    {
        return nullptr;
    }
    return nullptr;
}

extern "C" int kpu_camera_cast(const KpuCameraScene *scene, const double *start, const double *end,
                              double radius, KpuCameraProbe *result)
{
    using namespace zenith::cinema;
    if (!scene || !start || !end || !result || !(radius >= 0 && radius <= 1000))
    {
        return -1;
    }
    const auto origin = read(start);
    const auto target = read(end);
    if (!valid(origin) || !valid(target))
    {
        return -1;
    }
    const auto hit = scene->tree.cast({origin, target - origin, radius});
    result->fraction = hit.t;
    write(result->normal, hit.normal);
    result->face = hit.face;
    result->tests = hit.tests;
    return hit.face == none ? 0 : 1;
}

extern "C" int kpu_camera_step(const KpuCameraScene *scene, const KpuCameraControl *control,
                               KpuCameraPose *pose, KpuCameraFrame *frame)
{
    using namespace zenith::cinema;
    if (!scene || !control || !pose || !frame || !admissible(*control, *pose))
    {
        return -1;
    }
    KpuCameraPose next{};
    KpuCameraFrame output{};
    const Navigator camera{scene->tree, Framing::from(*control), output};
    const int status = camera.step(*control, *pose, next);
    if (status == 1)
    {
        *pose = next;
        *frame = output;
    }
    return status;
}

extern "C" void kpu_camera_release(KpuCameraScene *scene)
{
    delete scene;
}

extern "C" int kpu_camera_noise(uint8_t *output, uint32_t bytes)
{
    using zenith::cinema::ranks;
    if (!output || bytes != ranks.size())
    {
        return 0;
    }
    std::copy(ranks.begin(), ranks.end(), output);
    return 1;
}


struct KpuCameraShot
{
    zenith::cinema::Squad curve;
};

extern "C" int kpu_camera_shot(const KpuCameraScene *scene, const KpuCameraPlan *plan,
                               KpuCameraShot **shot, KpuCameraSchedule *schedule)
{
    if (!scene || !plan || !shot || !schedule || *shot)
    {
        return -1;
    }
    auto result = std::unique_ptr<KpuCameraShot>(new (std::nothrow) KpuCameraShot{});
    if (!result)
    {
        return -4;
    }
    auto &curve = result->curve;
    if (!curve.start(*plan))
    {
        return -1;
    }
    if (!curve.schedule())
    {
        return -2;
    }
    if (!curve.clear(scene->tree))
    {
        return -3;
    }
    *schedule = {curve.duration, curve.jerk, curve.speed, curve.probes};
    *shot = result.release();
    return 1;
}

extern "C" int kpu_camera_sample(const KpuCameraShot *shot, double seconds, KpuCameraImage *image)
{
    if (!shot || !image || !(seconds >= 0 && seconds <= shot->curve.duration))
    {
        return 0;
    }
    shot->curve.image(seconds, *image);
    return 1;
}

extern "C" void kpu_camera_cut(KpuCameraShot *shot)
{
    delete shot;
}
