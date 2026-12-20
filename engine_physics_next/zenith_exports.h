// 【模块职责】列出供本地引擎直接调用的物理步进函数。
// 【上游入口与下游输出】由 zenith_bridge.h 在 C 链接块引入，返回 1 表示成功，0 保持输入。
// 【线程模型与不变量】无隐式单例；数组使用 double，速度、冲量顺序均为法向、切向一、切向二。
// 【安全修改指南（供人类与轻量 AI 阅读）】修改形参须同步桥源码、注册表与独立 ABI 测试。
int kpu_contact_step(const double *velocity, double step_mass, double friction, double *impulse);
// state = (qw,qx,qy,qz, Lx,Ly,Lz)，L 为体坐标角动量；principal = (Jx,Jy,Jz)。
int kpu_rotation_step(double *state, const double *principal, double seconds);
// 调用者提供不重叠、至少 width * height 个单元的工作区；网格按 z 行 x 列排列。
int kpu_water_step(KpuWaterCell *grid, uint32_t width, uint32_t height, double spacing, double seconds,
                   KpuWaterCell *scratch, uint32_t capacity);
const KpuPhysicsV1 *kpu_register_v1(uint32_t abi, uint32_t bytes);
// 独立可选导出：不改变 v1 表尺寸。present 为 width * height 字节，各项只接受 0 或 1。
int kpu_water_region(KpuWaterCell *grid, uint32_t width, uint32_t height, double spacing, double seconds,
                     KpuWaterCell *scratch, uint32_t capacity, const uint8_t *present);
// 查询稠密八行和掩码内八个等长独立区段的分派能力；不足一组仍走标量。
uint32_t kpu_water_lanes(void);

// 脚部耦合：显式掩码，1..8 条路径，输出容量以字节计。0 失败不提交 grid 与结果，scratch 未定义。
#include "zenith_wading_types.h"
int kpu_water_stride(KpuWaterCell *grid, uint32_t width, uint32_t height, double spacing, double seconds,
                     KpuWaterCell *scratch, uint32_t capacity, const uint8_t *present,
                     const KpuFootPath *paths, uint32_t count, KpuFootExchange *results, uint32_t bytes);

// 双人练习室：mode=0 标量、1 SSE2、2 AVX2；backends 的第 mode 位表示该路径实际可用。
// 输入字：x、z 各两位 (0=静止,1=正向,2=负向)，按钮四位，RTT 毫秒十一位，插值毫秒七位。
// 读取 [tick-31,tick] 内的指定 304 字节帧；只能修正最近 150ms 内本人已核准的动作。
typedef struct KpuDuel KpuDuel;
uint32_t kpu_duel_backends(void);
KpuDuel *kpu_duel_create(uint64_t first, uint64_t second, uint32_t mode);
int kpu_duel_step(KpuDuel *duel, uint32_t first, uint32_t second);
int kpu_duel_correct(KpuDuel *duel, uint64_t tick, uint64_t uid, uint32_t input);
uint32_t kpu_duel_history(KpuDuel *duel, uint64_t tick, uint8_t *dst, uint32_t bytes);
#if !defined(_WIN32)
// 本地只读检查：结束与起点相等表示原判定只看这一点。失败不写输出。
typedef struct KpuDuelSpan
{
    uint64_t first_tick;
    uint64_t last_tick;
    double relative_from[3];
    double relative_to[3];
    double time[3]; // lo, hi, closest；只在 flags 的第一位为 1 时有效。
    uint32_t flags; // 竖直相交=1，几何相交=2，本样本防护=4。
} KpuDuelSpan;
int kpu_duel_strike_span(const KpuDuel *duel, uint32_t seat, uint32_t age, KpuDuelSpan *out);
#endif
void kpu_duel_release(KpuDuel *duel);

// 可选记录：仅开局前安装；并发读者必须在释放前退出。1..600 取末尾，0 取自动捕获的首个终局片段。
// 片段缓冲上限 15652 字节；播放只输出逐帧 DUL1（每帧 304 字节），不能恢复线上房间。失败不写输出。
uint32_t kpu_duel_record_bytes(void);
int kpu_duel_record(KpuDuel *duel);
uint32_t kpu_duel_clip(const KpuDuel *duel, uint32_t count, uint8_t *dst, uint32_t bytes);
uint32_t kpu_duel_play(const uint8_t *src, uint32_t bytes, uint32_t mode, uint8_t *dst, uint32_t capacity);

// 任意局部场景剖平面：点法线/切线允许全零，UV 线性插值，盖面有单独法向和切向。
typedef struct KpuSurfaceVertex
{
    double xyz[3];
    double normal[3];
    double tangent[3];
    double uv[2];
} KpuSurfaceVertex;
typedef struct KpuSurfaceFace
{
    uint32_t v[3];
} KpuSurfaceFace;
typedef struct KpuSliceView
{
    const KpuSurfaceVertex *vertices;
    const KpuSurfaceFace *triangles;
    uint32_t vertex_count;
    uint32_t triangle_count;
    uint32_t cap_begin;
    int32_t euler;
    uint32_t loops;
    uint32_t holes;
    uint32_t perturbed;
    uint32_t reserved;
    double cap_normal[3];
    double cap_tangent[3];
    double volume;
    double original_volume;
    double relative_error;
} KpuSliceView;
typedef struct KpuSlice KpuSlice;
// plane = nx,ny,nz,d，满足 n·x=d；成功为 1，其他值均不发布结果。
int kpu_mesh_slice(const KpuSurfaceVertex *vertices, uint32_t count, const KpuSurfaceFace *faces,
                   uint32_t triangles, const double *plane, KpuSlice **result);
// side 0/1 分别为负侧与正侧。视图由 handle 持有，释放后不可再使用。
int kpu_mesh_part(const KpuSlice *handle, uint32_t side, KpuSliceView *view, uint32_t bytes);
void kpu_mesh_release(KpuSlice *handle);

// 姿态五次惯性化状态为误差 [rad]、角速度 [rad/s]、角加速度 [rad/s²] 和实际过渡时间 [s]。
int kpu_blend(double initial, double velocity, double window, double elapsed, double *out4);
// state8 = (x,y,z,FOV,vx,vy,vz,vFOV)，kick4 是本帧起点速度增量，peak4 返回各分量有符号区间峰值。
int kpu_camera_spring(double *state8, const double *kick4, double seconds, double *peak4);
typedef struct KpuRibbonSample
{
    double center[3];
    double tangent[3];
    double normal[3];
    double left[3];
    double right[3];
    double time;
    double distance;
} KpuRibbonSample;
// xyz 有 count 组点，生成 intervals+1 个等弧长采样；仅接受 240 或 480 Hz。
int kpu_ribbon(const double *xyz, uint32_t count, const double *up, uint32_t rate, uint32_t intervals,
               double half_width, KpuRibbonSample *samples, uint32_t capacity);
// 逐帧等弧细分：保持原始控制帧时刻，原样率须整除输出率；停留帧也分配独立时间。
int kpu_ribbon_keys(const double *xyz, uint32_t count, const double *up, uint32_t rate, uint32_t source_rate,
                    double half_width, KpuRibbonSample *samples, uint32_t capacity);

// 两个局部凸块在同一世界坐标系中运动，姿态 w,x,y,z。velocity 和 angular 分别是 m/s 与世界轴 rad/s。
typedef struct KpuMovingHull
{
    const double *xyz;
    uint32_t count;
    double center[3];
    double velocity[3];
    double rotation[4];
    double angular[3];
} KpuMovingHull;
typedef struct KpuSweepResult
{
    double fraction;
    double normal[3];
    double point[3];
    double lower;
    double upper;
    uint32_t advances;
    uint32_t gjk;
} KpuSweepResult;
// 返回 1=发生接触，0=确认分离，-1=数值未裁决，-2=输入不合法；负值不得当作无接触。
int kpu_hull_sweep(const KpuMovingHull *a, const KpuMovingHull *b, double seconds, double skin,
                   KpuSweepResult *result);

// 场景只读几何。显式三角与地形均可选；地形行主序，沿局部 (1,0) 到 (0,1) 的对角线剖分。
typedef struct KpuCameraScene KpuCameraScene;
typedef struct KpuCameraGeometry
{
    const double *xyz;
    const uint32_t *triangles;
    uint32_t vertex_count;
    uint32_t face_count;
    const float *heights;
    uint32_t width;
    uint32_t height;
    double dx;
    double dz;
} KpuCameraGeometry;

typedef struct KpuCameraProbe
{
    double fraction;
    double normal[3];
    uint32_t face;
    uint32_t tests;
} KpuCameraProbe;

typedef struct KpuCameraControl
{
    double first[3];
    double second[3];
    double yaw;
    double pitch;
    double length;
    double minimum;
    double maximum;
    double fov_x;
    double aspect;
    double focus;
    double seconds;
    double air_height;
} KpuCameraControl;

// 每个本地视口独立保存；第一次调用须整体清零。弧度制，臂长和距离以米计。
typedef struct KpuCameraPose
{
    double eye[3];
    double length;
    double velocity;
    double yaw;
    double pitch;
    double slide;
    uint32_t live;
    // 预测器只保存上一帧所需臂长，不接收未来场景。
    double fit;
} KpuCameraPose;

typedef struct KpuCameraFrame
{
    double pivot[3];
    double forward[3];
    double primary[2];
    double secondary[2];
    double fov_x;
    double desired;
    double limit;
    double opacity;
    double avoidance;
    double whiskers[16];
    uint64_t fade_mask;
    uint32_t flags;
    uint32_t casts;
    uint32_t tests;
} KpuCameraFrame;

// create 复制输入；并发读场景时仍须每视口单写。cast: 1 碰撞 / 0 无碰撞 / -1 参数异常。
KpuCameraScene *kpu_camera_create(const KpuCameraGeometry *geometry);
int kpu_camera_cast(const KpuCameraScene *scene, const double *start, const double *end,
                    double radius, KpuCameraProbe *result);
// step: 1 成功；-1 非法输入，-2 锚点被包围，-3 连续区间无安全过渡，-4 锚点或旧镜位在地表下。失败不提交姿态。
int kpu_camera_step(const KpuCameraScene *scene, const KpuCameraControl *control,
                    KpuCameraPose *pose, KpuCameraFrame *frame);
// 宿主明确确认地面网格是完整闭合有效域时才选此入口。缺网格、锚点/旧镜位越界均返回 -4。
int kpu_camera_step_ground_domain(const KpuCameraScene *scene, const KpuCameraControl *control,
                                  KpuCameraPose *pose, KpuCameraFrame *frame);
void kpu_camera_release(KpuCameraScene *scene);
// 返回 64 个 8×8 像素测试阈值，以行优先存放 0..63 秩。
int kpu_camera_noise(uint8_t *ranks, uint32_t bytes);

// SQUAD 片段四个关键姿态按 w,x,y,z 连排。中间两帧为片段端点；轴向约定 +Z 朝前，+Y 朝上。
typedef struct KpuCameraShot KpuCameraShot;
typedef struct KpuCameraPlan
{
    double wxyz[16];
    double pivot[3];
    double arm;
    double requested;
} KpuCameraPlan;

typedef struct KpuCameraSchedule
{
    double seconds;
    double jerk_bound;
    double speed_bound;
    uint32_t probes;
} KpuCameraSchedule;

typedef struct KpuCameraImage
{
    double wxyz[4];
    double eye[3];
    double forward[3];
    double up[3];
} KpuCameraImage;

// 1 成功，-1 输入或分支歧义，-2 不能保证加加速度，-3 不能保证路径无阻挡，-4 分配失败。
int kpu_camera_shot(const KpuCameraScene *scene, const KpuCameraPlan *plan,
                    KpuCameraShot **shot, KpuCameraSchedule *schedule);
int kpu_camera_sample(const KpuCameraShot *shot, double seconds, KpuCameraImage *image);
void kpu_camera_cut(KpuCameraShot *shot);

// 活跃标签：以像素为单位。age 为宿主提供的非负秒数，保持 serial 唯一；首帧 placed=0。
// style bits 0..2：普通、火、冰、雷、暗；另加 8 提示角标，16 弹性金边。颜色为 0xRRGGBBAA。
typedef struct KpuHudLabel
{
    double anchor[2];
    double center[2];
    double size[2];
    double age;
    double lifetime;
    double scale;
    uint32_t serial;
    uint32_t style;
    uint32_t placed;
    uint32_t top;
    uint32_t bottom;
    uint32_t outline;
} KpuHudLabel;

// 固定一步松弛，1 成功，-1 无效输入，-2 当前屏幕容不下保守布局；失败时保留全部标签原状。
int kpu_hud_relax(KpuHudLabel *labels, uint32_t count, double width, double height);

// 自有七段字形 0..9 和一个角标，11 个 32×48 单元排成单行，RGB8 距离场，中心值 0.5，跨度 8 像素。
int kpu_hud_atlas(uint8_t *rgb, uint32_t bytes);
typedef struct KpuHudSprite
{
    double rect[4];
    double uv[4];
    uint32_t top;
    uint32_t bottom;
    uint32_t outline;
    uint32_t glyph;
    uint32_t serial;
} KpuHudSprite;
// 按输入顺序生成图元。返回正数为实际图元数，-1 输入非法，-2 容量不足（每标签最多 21 个图元）。
int kpu_hud_batch(const KpuHudLabel *labels, const uint64_t *values, uint32_t count,
                  KpuHudSprite *sprites, uint32_t capacity);

#include "zenith_fabric_types.h"
typedef struct KpuFabric KpuFabric;
// 单角色模型。全程保留原始 240Hz 时序；due 返回绝对呈现帧所需步数，非法时返回 -1。
KpuFabric *kpu_fabric_create(const KpuFabricPose *initial);
int kpu_fabric_due(const KpuFabric *model, uint64_t frame, uint32_t fps);
int kpu_fabric_advance(KpuFabric *model, const KpuFabricPose *poses, uint32_t count);
int kpu_fabric_read(const KpuFabric *model, KpuFabricFrame *out, uint32_t bytes);
void kpu_fabric_release(KpuFabric *model);

#include "zenith_pose_types.h"
typedef struct KpuRig KpuRig;
// 首帧无扰动。后续逐微步返回 1 成功，-1 输入非法，-2 速度或旋转分支越界，-3 身体测量无效。
KpuRig *kpu_rig_create(const KpuRigConfig *config, const KpuRigPose *initial);
int kpu_rig_step(KpuRig *rig, const KpuRigPose *pose, KpuRigFrame *out, uint32_t bytes);
void kpu_rig_release(KpuRig *rig);
