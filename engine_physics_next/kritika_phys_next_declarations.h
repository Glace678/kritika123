// 【模块职责】定义旧代物理 C ABI 的数量上限、结构与函数签名。
// 【上游入口与下游输出】由 kritika_phys_next.h 包含，供本机实现及绑定共享。
// 【线程模型与不变量】此段必须同时合法于 C/C++；结构顺序和数组大小属于 ABI。
// 【安全修改指南（供人类与轻量 AI 阅读）】改声明后比对结构布局与导出入口，重新验证旧代回放。
// Included by its public ABI header; keep these declarations valid in C and C++.
enum
{
    KP_BODY_COUNT = 1000,
    KP_DROPS = 4000,
    KP_N = 256,
    KP_CLOTH = 512
};
typedef struct kp_world kp_world;
/* Per-thread result of the most recent world creation or fixed step. Other calls do not clear it. */
enum kp_world_error {
    KP_WORLD_OK, KP_WORLD_MISSING, KP_WORLD_NO_MEMORY, KP_WORLD_BACKEND,
    KP_WORLD_CREATE_FAILED, KP_WORLD_STEP_FAILED
};
int kp_last_world_error(void);
kp_world *kp_create(uint32_t seed, int scalar_only);
void kp_destroy(kp_world *world);
int kp_simd(const kp_world *world);
/* One fixed step, 1/120 s. Snapshot serialization never includes C++ padding. */
int kp_step(kp_world *world);
int kp_splash(kp_world *world, int x, int z, float energy);
/* Returns the full byte count. A null or undersized buffer is a size query and is not changed. */
size_t kp_snapshot(const kp_world *world, void *output, size_t size);
/* Index 0: ticks; 1: water landings; 2: rigid collisions. Unknown counter: zero. */
uint64_t kp_counter(const kp_world *world, int index);
/* Convex hulls: packed XYZ triples, no transform is applied. Returns
 * 1 + unit XYZ normal and depth, 0 separated, -1 malformed, -2 degenerate. */
int kp_convex(const float *a, int na, const float *b, int nb, float normal_depth[4]);
