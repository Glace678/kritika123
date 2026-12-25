// 【模块职责】将三角场景、镜头球查询、视角控制和近距遮罩接入本机 C 相机桥。
// 【上游入口与下游输出】显式创建只读场景，逐帧提交主次关注点并取回可发布位姿；卸载时配对释放。
// 【线程模型与不变量】局部相机状态只在成功帧提交。调用方持有场景句柄，最后一次查询后才释放。
// 【安全修改指南（供人类与轻量 AI 阅读）】新增视口字段要核对 C 成员布局及脚本侧偏移，不能复用旧尺寸。
#include "zenith_bridge.h"
#include "../native_runtime_bridge/camera_director/whisker_spring_arm.hpp"
#include "../native_runtime_bridge/camera_director/motion_squad.hpp"
#include "../native_runtime_bridge/camera_director/coulomb_damage_hud.hpp"
#include "../native_runtime_bridge/camera_director/caption_atlas.hpp"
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

static int stepCamera(const KpuCameraScene *scene, const KpuCameraControl *control,
                      KpuCameraPose *pose, KpuCameraFrame *frame, bool boundedGround)
{
    using namespace zenith::cinema;
    if (!scene || !control || !pose || !frame || !admissible(*control, *pose))
    {
        return -1;
    }
    KpuCameraPose next{};
    KpuCameraFrame output{};
    const Navigator camera{scene->tree, Framing::from(*control), output, boundedGround};
    const int status = camera.step(*control, *pose, next);
    if (status == 1)
    {
        *pose = next;
        *frame = output;
    }
    return status;
}

extern "C" int kpu_camera_step(const KpuCameraScene *scene, const KpuCameraControl *control,
                               KpuCameraPose *pose, KpuCameraFrame *frame)
{
    return stepCamera(scene, control, pose, frame, false);
}

extern "C" int kpu_camera_step_ground_domain(const KpuCameraScene *scene, const KpuCameraControl *control,
                                             KpuCameraPose *pose, KpuCameraFrame *frame)
{
    return stepCamera(scene, control, pose, frame, true);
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

extern "C" int kpu_hud_relax(KpuHudLabel *labels, uint32_t count, double width, double height)
{
    using namespace zenith::overlay;
    if (!labels || !count || count > limit || !(width >= 1 && width <= 32768 && height >= 1 && height <= 32768))
    {
        return -1;
    }
    Layout layout;
    layout.count = static_cast<int>(count);
    layout.viewport = {width, height};
    if (!layout.prepare(labels))
    {
        return -1;
    }
    if (!layout.adjust())
    {
        return -2;
    }
    layout.commit(labels);
    return 1;
}

extern "C" int kpu_hud_atlas(uint8_t *rgb, uint32_t bytes)
{
    using namespace zenith::overlay;
    if (!rgb || bytes != textureBytes)
    {
        return 0;
    }
    bake(rgb);
    return 1;
}

extern "C" int kpu_hud_batch(const KpuHudLabel *labels, const uint64_t *values, uint32_t count,
                             KpuHudSprite *sprites, uint32_t capacity)
{
    using namespace zenith::overlay;
    if (!labels || !values || !sprites || !count || count > limit)
    {
        return -1;
    }
    CaptionSerials serials;
    Text text[limit];
    unsigned total = 0;
    for (unsigned i = 0; i < count; ++i)
    {
        const auto &label = labels[i];
        Glyph validation;
        if (label.placed != 1 || !validation.prepare(label) || label.scale != validation.scale
            || !serials.insert(label.serial))
        {
            return -1;
        }
        text[i].format(values[i], (label.style & 8) != 0);
        total += text[i].length;
    }
    if (capacity < total)
    {
        return -2;
    }
    for (unsigned i = 0; i < count; ++i)
    {
        text[i].quads(labels[i], sprites);
        sprites += text[i].length;
    }
    return int(total);
}
