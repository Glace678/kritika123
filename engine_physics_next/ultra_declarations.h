// 【模块职责】公开单房间原生物理查询及调用方自有的只读几何副本。
// 【上游入口与下游输出】由 ultra.h 在 C 链接域中包含；由 C、C++、Java 及本地命令工具调用。
// 【线程模型与不变量】同一房间只允许单线程访问；不保留跨语言的外部指针。
// 【安全修改指南（供人类与轻量 AI 阅读）】变更布局后核对 ctypes 长度与历史快照兼容性。
void *kpu_create(uint32_t seed);
void kpu_release(void *);
int kpu_live(void);
int kpu_step(void *);
int kpu_valid(void *);
uint64_t kpu_metric(void *, int);
size_t kpu_snapshot(void *, void *, size_t);
int kpu_cage(void *, const float *xyzxyzr, int count);
int kpu_wall(float start, float speed, float radius, float *pos);

// 局部顶点坐标和世界位姿分开。四元数顺序为 w,x,y,z；neighbors 第 i 位代表相邻碎片 i。
typedef struct KpuShardView
{
    uint32_t vertices;
    uint32_t faces;
    uint32_t neighbors;
    float volume;
    double position[3];
    double quaternion[4];
    double residual[4];
    double xyz[64][3];
    uint32_t tri[128][3];
} KpuShardView;
int kpu_shard(void *obj, uint32_t index, KpuShardView *out, uint32_t bytes);

// 原创本地道场：首拍前绑定柱体，单拍最多提交一个动画扫掠，推进后读取接触和关节姿态。
typedef struct KpuSwingFrame
{
    uint32_t tick;
    uint32_t kind;
    uint32_t doll;
    uint32_t joint;
    uint32_t pieces;
    uint32_t reserved;
    double fraction;
    double point[3];
    double impulse[3];
    double anchor[3];
    double angularImpulse[3];
    double omega[3];
    double rotation[4];
} KpuSwingFrame;
int kpu_room_bind_pillar(void *world, const double center[3], const double half[3]);
int kpu_room_drive_swing(void *world, const double from[3], const double to[3], double impulse);
int kpu_room_read_swing(void *world, KpuSwingFrame *out, uint32_t bytes);

#include "zenith_fabric_types.h"
// 房间每拍 120Hz。仅首拍前可绑定；此后每拍先送两份 240Hz 姿态，再调 kpu_step。
int kpu_room_bind_fabric(void *world, const KpuFabricPose *initial);
int kpu_room_drive_fabric(void *world, const KpuFabricPose *pair, uint32_t count);
int kpu_room_read_fabric(void *world, KpuFabricFrame *out, uint32_t bytes);
