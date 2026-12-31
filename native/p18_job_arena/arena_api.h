/* 【职责】给自有离线渲染/声学工作台提供普通 C ABI；不加载到受保护的原游戏。
 * 【约定】单所有者；显式场景、输入射线与调用者输出；Telemetry 版本为 1。
 * 【不变量】每帧资源回收后 run 才返回，句柄不能跨并发命令共用。
 * 【修改指南】字段加在新版本，不增加可能触碰账号、输入钩子或进程访问的入口。 */
#pragma once
#include <stddef.h>
#include <stdint.h>
#if defined(_WIN32)
#define P18_JOB_API __declspec(dllexport)
#else
#define P18_JOB_API __attribute__((visibility("default")))
#endif
#ifdef __cplusplus
extern "C" {
#endif
typedef struct {
    uint32_t bytes, owner, stolen, lockfree;
    uint64_t arena_water, frame, ray_visits;
} P18JobFacts;
typedef enum {
    P18_JOBS_OK = 0,
    P18_JOBS_ERR_INVALID_ARG = 1,
    P18_JOBS_ERR_NOT_READY = 2,
    P18_JOBS_ERR_ARENA_OOM = 3,
    P18_JOBS_ERR_OVERFLOW = 4,
    P18_JOBS_ERR_LANE_FAILED = 5
} P18JobsError;
P18_JOB_API void* p18_jobs_create(unsigned lanes);
P18_JOB_API void p18_jobs_destroy(void* handle);
P18_JOB_API int p18_jobs_scene(void* handle, const double* xyz, unsigned vertices, const uint32_t* faces,
                               unsigned triangles);
P18_JOB_API int p18_jobs_rays(void* handle, const double* rays, unsigned count, unsigned grain,
                              uint32_t* masks, P18JobFacts* facts);
P18_JOB_API int p18_jobs_last_error(const void* handle);
#ifdef __cplusplus
}
static_assert(sizeof(P18JobFacts) == 40, "P18JobFacts ABI size mismatch");
static_assert(offsetof(P18JobFacts, arena_water) == 16 && offsetof(P18JobFacts, arena_water) % 8 == 0,
              "P18JobFacts::arena_water ABI offset mismatch");
static_assert(offsetof(P18JobFacts, frame) == 24 && offsetof(P18JobFacts, frame) % 8 == 0,
              "P18JobFacts::frame ABI offset mismatch");
static_assert(offsetof(P18JobFacts, ray_visits) == 32 && offsetof(P18JobFacts, ray_visits) % 8 == 0,
              "P18JobFacts::ray_visits ABI offset mismatch");
#endif
