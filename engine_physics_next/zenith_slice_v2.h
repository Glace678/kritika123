// 【模块职责】声明独立道具剖面与表面细节查询接口。
// 【上游入口与下游输出】宿主传入已有顶点与面，读取新网格视图。
// 【线程模型与不变量】不改第一版接口、KpuSliceView 尺寸或外皮坐标。
// 【安全修改指南（供人类与轻量 AI 阅读）】先核对旧宿主兼容性，再验证新版本输出。
// 独立静态道具剖面 ABI。绝不修改原 KpuSliceView 大小或外皮 UV。
#pragma once
#include "zenith_bridge.h"
#if defined(_WIN32)
#define KZS_API __declspec(dllexport)
#else
#define KZS_API __attribute__((visibility("default")))
#endif
#ifdef __cplusplus
extern "C" {
#endif
typedef struct KzsSurfaceDetails {
  double volume, center[3], inertia[9], cap_area, uv_min[2], uv_max[2];
} KzsSurfaceDetails;
// 输出独占，调用方用 kpu_mesh_release 释放；失败不转移所有权。
KZS_API int kzs_slice_mesh_v2(const KpuSurfaceVertex *, uint32_t,
                              const KpuSurfaceFace *, uint32_t,
                              const double plane[4], KpuSlice **);
// 正密度 1；惯量以各半体自己质心为原点，世界轴行优先。范围只对盖面有效。
KZS_API int kzs_surface_details_v2(const KpuSlice *, uint32_t side,
                                   KzsSurfaceDetails *, uint32_t bytes);
// 一次导出所有盖面角 UV；需要 6 * (triangle_count - cap_begin) 个 double。
KZS_API int kzs_cap_uv_v2(const KpuSlice *, uint32_t side,
                          const KzsSurfaceDetails *, double *uv,
                          uint32_t capacity);
#ifdef __cplusplus
}
#endif
