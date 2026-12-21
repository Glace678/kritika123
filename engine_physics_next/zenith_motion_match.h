/* 职责：业主已授权、非战斗步行的 18 维离线姿态匹配；不读取游戏、不写动作时钟。
 * 上下游：调用者按字段说明上传有限浮点行；得到源 clip/frame 和视觉层偏差衰减。
 * 线程：创建和释放独占；已建索引不可变，可并发只读查询。mode != 1
 * 总是原样旁路。 修改：新特征开新
 * ABI，不改现有原版片段、时间、命中、取消或判定。 */
#pragma once
#include <stdint.h>
#if defined(_WIN32)
#define P18MM __declspec(dllexport)
#else
#define P18MM __attribute__((visibility("default")))
#endif
#ifdef __cplusplus
extern "C" {
#endif
typedef struct P18Mm P18Mm;
enum { P18_MM_DIMS = 18, P18_MM_NONCOMBAT = 1 };
typedef struct {
  float values[P18_MM_DIMS];
  uint32_t clip, frame;
} P18PoseRow;
typedef struct {
  uint32_t clip, frame;
  double squared_cost;
  uint32_t visited;
} P18PoseChoice;
/* Divisors > 0 expressed in the same units as their input. Input rows must have
 * unique clip/frame pairs. */
P18MM P18Mm *p18_mm_create(const P18PoseRow *rows, uint32_t count,
                           const float *divisors);
P18MM void p18_mm_destroy(P18Mm *index);
/* 1 matched, 0 bypass (including combat/unknown), -1 bad boundary. Non-success
 * never writes output. */
P18MM int p18_mm_choose(const P18Mm *index, uint32_t mode, const float *query,
                        P18PoseChoice *out);
/* An additive scalar's quintic from (offset, velocity, acceleration) to zero. 0
 * defers impossible monotone switches; never modifies input derivatives to make
 * a case look successful. */
P18MM int p18_mm_curve(double offset, double velocity, double acceleration,
                       double seconds, double *coeff);
P18MM int p18_mm_sample(const double *coeff, double seconds, double time,
                        double *pva);
/* Implicit, critically damped visual micro-lean; no authority over root motion
 * or gameplay. */
P18MM int p18_mm_lean(double dt, double hz, double goal,
                      double *position_velocity);
#ifdef __cplusplus
}
#endif
