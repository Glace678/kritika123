/* 【职责】只查询当前进程、当前 PE 标志和设备分组，不读其他进程。
 * 【输入输出】版本化的固定字段，UINT_MAX 或 0 的未知值约定见 README。
 * 【不变量】不修改程序头或系统策略；最大连续块不是可承诺的物理 RAM。
 * 【修改指南】查询并不等于自愈；释放操作只允许处理自己拥有的冷缓存。 */
#pragma once
#include "arena_api.h"
#ifdef __cplusplus
extern "C" {
#endif
typedef struct {
    uint32_t bytes, pointer_bits, free_known, executable_laa;
    uint64_t largest_free, total_free, working_set;
} P18Address;
typedef struct {
    uint32_t bytes, physical, logical, efficiency_classes, quota_lanes;
} P18Topology;
P18_JOB_API int p18_jobs_address(P18Address* out);
P18_JOB_API int p18_jobs_topology(P18Topology* out);
#ifdef __cplusplus
}
static_assert(sizeof(P18Address) == 40, "P18Address ABI size mismatch");
static_assert(offsetof(P18Address, largest_free) == 16 && offsetof(P18Address, largest_free) % 8 == 0,
              "P18Address::largest_free ABI offset mismatch");
static_assert(offsetof(P18Address, total_free) == 24 && offsetof(P18Address, total_free) % 8 == 0,
              "P18Address::total_free ABI offset mismatch");
static_assert(offsetof(P18Address, working_set) == 32 && offsetof(P18Address, working_set) % 8 == 0,
              "P18Address::working_set ABI offset mismatch");
static_assert(sizeof(P18Topology) == 20, "P18Topology ABI size mismatch");
#endif
