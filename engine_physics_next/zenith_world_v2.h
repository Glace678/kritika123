// 【模块职责】声明滨水展景实例的创建、步进、读取和释放。
// 【上游入口与下游输出】宿主创建实例后读取只读视图，结束时归还所有权。
// 【线程模型与不变量】单写者每拍推进一帧，视图生命周期受世界约束。
// 【安全修改指南（供人类与轻量 AI 阅读）】更新公开接口前核对旧调用者、步长和释放顺序。
/* 自有滨水展景。单写者、每拍 1/60
 * 秒；只读视图直到释放世界一直有效。不会操作外部游戏。 */
#pragma once
#include "zenith_fabric_types.h"
#include <stdint.h>
#ifdef _WIN32
#define KW2_API __declspec(dllexport)
#else
#define KW2_API __attribute__((visibility("default")))
#endif
#ifdef __cplusplus
extern "C" {
#endif
enum { KW2_GRID = 24, KW2_REEDS = 64, KW2_RAFT = 20, KW2_CROP = 32 };
typedef struct Kw2View {
  uint32_t tick, microsteps, broken, bonds, marks, groups, filled, fault;
  double x, z, vx, vz, water_mass, wave, flow_energy, reaction, wet, cloth_tip,
      reed_peak, print_peak, raft_volume, stretch, contact_depth, press_work;
  float water[KW2_GRID * KW2_GRID], prints[KW2_CROP * KW2_CROP],
      reed[KW2_REEDS * 2], cork[KW2_RAFT * 3], cape[KPU_FABRIC_PANEL * 3];
} Kw2View;
KW2_API const char *kw2_error(void);
KW2_API void *kw2_create(int filled);
KW2_API void kw2_destroy(void *world);
KW2_API int kw2_control(void *world, double wish_x, double wish_z, int wind,
                        int tug);
KW2_API int kw2_step(void *world, double seconds);
KW2_API const Kw2View *kw2_view(const void *world);
KW2_API const KpuFabricFrame *kw2_cloth(const void *world);
KW2_API uint32_t kw2_view_bytes(void);
KW2_API double kw2_print_at(const void *world, double x, double z);
#ifdef __cplusplus
}
#endif
