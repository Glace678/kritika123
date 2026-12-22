// 【模块职责】声明地面采样、腿部姿态和提示接口。
// 【上游入口与下游输出】跨平台调用者按这里的结构和缓冲长度传输数据。
// 【线程模型与不变量】接口采用 C 布局，宿主与库必须使用同版本声明。
// 【安全修改指南（供人类与轻量 AI 阅读）】改字段或导出前核对头文件和实现的布局。
// 只读普通地形三角形与自有姿态显示层。单位米；Y 向上；不改变游戏碰撞或时序。
#pragma once
#include <stdint.h>
#ifdef _WIN32
#define KZG_API __declspec(dllexport)
#else
#define KZG_API __attribute__((visibility("default")))
#endif
#ifdef __cplusplus
extern "C" {
#endif
typedef struct KzgGroundHit {
  double height, normal[3];
  uint32_t triangle;
} KzgGroundHit;
typedef struct KzgLeg {
  double hip[3], knee[3], ankle[3], target[3], up[3];
  uint32_t planted;
} KzgLeg;
typedef struct KzgSolved {
  double hip[3], knee[3], ankle[3], sole_wxyz[4], error;
  uint32_t reached;
} KzgSolved;
// triangle_positions 每个三角形 9 个 double；查询 (x,z)
// 上方能看见的最高上表面。
KZG_API int kzg_ground_ray(const double *triangle_positions, uint32_t triangles,
                           double x, double z, KzgGroundHit *out);
// 两腿共用一次骨盆垂直补偿；未着地的一侧整条保留原姿态加相同骨盆平移。
KZG_API int kzg_legs(const KzgLeg *pair, KzgSolved *results,
                     double *pelvis_offset);
typedef struct KzgCues {
  double t, next, last, phase, eye, neck, chest, breath, blink;
  uint32_t rng, blinks;
} KzgCues;
KZG_API void kzg_cues_start(KzgCues *state, uint32_t seeded);
KZG_API int kzg_cues_step(KzgCues *state, double dt, double authored_bpm,
                          double target_yaw_degrees);
#ifdef __cplusplus
}
#endif
