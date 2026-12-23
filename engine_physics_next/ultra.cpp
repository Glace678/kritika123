// 【模块职责】驱动原生耦合物理房间并通过 C ABI 读取计数器及无墙钟快照。
// 【上游入口与下游输出】kpu_step 推进 Room::advance，kpu_snapshot 输出旧布局前缀和双精度状态尾部。
// 【线程模型与不变量】同房间外部串行调用，失败冻结该房间；生命周期计数跨房间原子更新。
// 【安全修改指南（供人类与轻量 AI 阅读）】新增持久物理量须同时更新有效性检查、快照与双运行复核。
#include "ultra_room.hpp"

extern "C" void *kpu_create(uint32_t seed)
{
    try
    {
        auto p = new Room(seed);
        ++living;
        return p;
    }
    catch (...)
    {
        return nullptr;
    }
}
extern "C" void kpu_release(void *obj)
{
    if (obj)
    {
        delete static_cast<Room *>(obj);
        --living;
    }
}
extern "C" int kpu_live()
{
    return living.load();
}
extern "C" int kpu_step(void *obj)
{
    Room *p = static_cast<Room *>(obj);
    if (!p || p->bad)
    {
        return 0;
    }

    auto start = Clock::now();
    try
    {
        if (!p->advance())
        {
            return 0;
        }
        p->nanos += std::chrono::duration_cast<std::chrono::nanoseconds>(Clock::now() - start).count();
        return 1;
    }
    catch (...)
    {
        p->bad = true;
        return 0;
    }
}
extern "C" int kpu_valid(void *obj)
{
    auto *p = static_cast<Room *>(obj);
    return p && !p->bad && p->valid();
}
extern "C" uint64_t kpu_metric(void *obj, int i)
{
    return obj ? static_cast<Room *>(obj)->value(i) : 0;
}
extern "C" size_t kpu_snapshot(void *obj, void *dst, size_t n)
{
    return obj ? static_cast<Room *>(obj)->dump(dst, n) : 0;
}
extern "C" int kpu_cage(void *obj, const float *tubes, int count)
{
    Room *p = static_cast<Room *>(obj);
    if (!p || p->tick || count < 1 || count > 8 || !tubes)
    {
        return 0;
    }

    for (int i = 0; i < count; ++i)
    {
        for (int j = 0; j < 7; j++)
        {
            if (!std::isfinite(tubes[i * 7 + j]) || std::abs(tubes[i * 7 + j]) > 3.f)
            {
                return 0;
            }
        }

        if (tubes[7 * i + 6] < .005f || tubes[7 * i + 6] > .42f)
        {
            return 0;
        }
    }
    for (int i = 0; i < count; ++i)
    {
        auto t = tubes + 7 * i;
        p->fabric.cage[i] = {{t[0], t[1], t[2]}, {t[3], t[4], t[5]}, t[6]};
    }
    p->fabric.capsules = count;
    return 1;
}
extern "C" int kpu_wall(float start, float speed, float radius, float *pos)
{
    if (!pos || !std::isfinite(start + speed + radius) || radius <= 0 || radius > 2 ||
        std::abs(speed) > 500)
    {
        return -1;
    }

    using namespace zenith::geometry;
    const double travel = speed * double(dt);
    const double extent = .025 + radius;
    if (std::abs(start) <= extent)
    {
        // 旧接口只报告从外向内的穿越；起点已在板内的查询仍允许离开。
        *pos = float(start + travel);
        return 0;
    }
    const Vector center{};
    const auto corners = boxVertices({extent, 8, 8});
    const Travel moving{{&center, 1}, {start, 0, 0}, {travel, 0, 0}, {}, {}, 0};
    const Travel fixed{corners, {}, {}, {}, {}, corners.front().norm()};
    const auto found = sweep(moving, fixed, 0.);
    if (found.status < 0)
    {
        return -1;
    }
    const double separation = found.status ? std::copysign(.000001, start) : 0.;
    *pos = float(start + travel * found.fraction + separation);
    return found.status;
}

// 只读输出该房间的局部碎块几何。渲染位置与旋转单独给出，不将浮点变换误差烘入原拓扑。
extern "C" int kpu_shard(void *obj, uint32_t index, KpuShardView *out, uint32_t bytes)
{
    const auto *room = static_cast<const Room *>(obj);
    if (!room || room->bad || !room->blocks.block.broken || index >= F || !out || bytes != sizeof(*out))
    {
        return 0;
    }
    const auto &scene = room->blocks.block;
    const auto &item = scene.pieces[index];
    KpuShardView view{};
    view.vertices = item.n;
    view.faces = item.t;
    view.neighbors = item.neighbors;
    view.volume = item.volume;
    const auto pos = room->blocks.p[index + B];
    const auto attitude = room->blocks.orientation[index + B];
    view.position[0] = pos.x;
    view.position[1] = pos.y;
    view.position[2] = pos.z;
    view.quaternion[0] = attitude.scalar;
    view.quaternion[1] = attitude.axis.x;
    view.quaternion[2] = attitude.axis.y;
    view.quaternion[3] = attitude.axis.z;
    for (int i = 0; i < item.n; ++i)
    {
        view.xyz[i][0] = item.verts[i].x;
        view.xyz[i][1] = item.verts[i].y;
        view.xyz[i][2] = item.verts[i].z;
    }
    for (int i = 0; i < item.t; ++i)
    {
        for (int j = 0; j < 3; ++j)
        {
            view.tri[i][j] = item.triangles[i][j];
        }
    }
    std::copy_n(scene.residual, 4, view.residual);
    *out = view;
    return 1;
}

extern "C" int kpu_room_bind_pillar(void *world, const double center[3], const double half[3])
{
    auto *room = static_cast<Room *>(world);
    if (!room || room->bad || room->tick || room->scene.bound || !scenePoint(center) || !half)
    {
        return 0;
    }
    return room->scene.place(ultra::world(center), {half[0], half[1], half[2]});
}

extern "C" int kpu_room_drive_swing(void *world, const double from[3], const double to[3], double impulse)
{
    auto *room = static_cast<Room *>(world);
    const bool validSegment = scenePoint(from) && scenePoint(to) && impulse > 0 && impulse <= 24.;
    if (!room || room->bad || !room->scene.bound || !validSegment)
    {
        return 0;
    }
    return room->scene.enqueue(ultra::world(from), ultra::world(to), float(impulse));
}

extern "C" int kpu_room_read_swing(void *world, KpuSwingFrame *out, uint32_t bytes)
{
    const auto *room = static_cast<const Room *>(world);
    if (!room || room->bad || !room->scene.bound || !out || bytes != sizeof(*out))
    {
        return 0;
    }
    *out = room->scene.last;
    return 1;
}

extern "C" int kpu_room_bind_fabric(void *world, const KpuFabricPose *initial)
{
    auto *room = static_cast<Room *>(world);
    if (!room || room->bad || room->wearable || room->tick || !initial)
    {
        return 0;
    }
    using zenith::fabric::Garment;
    auto next = std::unique_ptr<Garment>(new (std::nothrow) Garment{});
    if (!next || !next->bind(*initial))
    {
        return 0;
    }
    room->wearable = std::move(next);
    return 1;
}

extern "C" int kpu_room_drive_fabric(void *world, const KpuFabricPose *pair, uint32_t count)
{
    auto *room = static_cast<Room *>(world);
    if (!room || room->bad || !room->wearable || !pair || count != 2 || room->queued)
    {
        return 0;
    }
    zenith::fabric::Body review;
    if (!review.fit(pair[0]) || !review.fit(pair[1]))
    {
        return 0;
    }
    room->samples[0] = pair[0];
    room->samples[1] = pair[1];
    room->queued = true;
    return 1;
}

extern "C" int kpu_room_read_fabric(void *world, KpuFabricFrame *out, uint32_t bytes)
{
    auto *room = static_cast<Room *>(world);
    if (!room || room->bad || !room->wearable || !out || bytes != sizeof(*out))
    {
        return 0;
    }
    room->wearable->snapshot(*out);
    return 1;
}
