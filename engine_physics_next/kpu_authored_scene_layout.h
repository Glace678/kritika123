// 【模块职责】声明 C/C++ 一致的原创物理输入、接触和碎片布局。
// 【上游入口与下游输出】通过 kpu_authored_scene_v1.h 公开，调用方与绑定取相同布局。
// 【线程模型与不变量】固定宽度数字；布局与字段顺序一同锁定。
// 【安全修改指南】调整字段前必须升级 ABI，并核对 C11、C++20 及 Java 互操作。
enum { KPU_AUTHORED_JOINTS = 24, KPU_AUTHORED_STEPS = 64, KPU_AUTHORED_SHARDS = 20 };

typedef struct {
    double center[3], attitude[4], half[3];
    double rig_origin[3], rig_attitude[4];
    uint32_t seed, padding;
} KpuAuthoredGeometry;

typedef struct {
    int32_t parent;
    uint32_t padding;
    double local_point[3], radius, inverse_inertia;
} KpuAuthoredJoint;

typedef struct {
    uint32_t tick, padding;
    double from[3], to[3], impulse;
} KpuAuthoredControl;

typedef struct {
    uint32_t tick, kind, joint, shard_count;
    double fraction, point[3], impulse[3], anchor[3], torque[3], angular_delta[3];
} KpuAuthoredHit;

typedef struct {
    uint32_t vertices, triangles;
    double xyz[64][3];
    uint8_t faces[128][3];
} KpuAuthoredShard;

// Requires count hit slots and 20 shard slots. All buffers must be valid and disjoint.
// 0 success; -1 invalid arguments; -2 unresolved internal fracture. Hit kind: 0/1/2/3 = miss/prop/rig/uncertain.
int kpu_authored_scene_v1(const KpuAuthoredGeometry *, const KpuAuthoredJoint *, uint32_t joint_count,
    const KpuAuthoredControl *, uint32_t count, KpuAuthoredHit *, KpuAuthoredShard *);
