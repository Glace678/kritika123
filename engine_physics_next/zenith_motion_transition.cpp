// 【模块职责】在动作片段之间生成连续的可视姿态过渡。
// 【上游入口与下游输出】读取当前二阶边界，以五次曲线计算过渡采样。
// 【线程模型与不变量】只改变显示层；不改变技能或物理结算时刻。
// 【安全修改指南（供人类与轻量 AI 阅读）】检查两端位置、速度和加速度连续。
/* 可视层：五次曲线从实际二阶边界过渡；Bezier 控制点同序是无反向穿越的充分条件。
 */
#include "zenith_motion_match.h"
#include <algorithm>
#include <cmath>
namespace {
bool duration(double t) { return std::isfinite(t) && t >= .08 && t <= .22; }
} // namespace
int p18_mm_curve(double x, double v, double a, double t, double *c) {
  if (!c || !duration(t) || !std::isfinite(x) || !std::isfinite(v) ||
      !std::isfinite(a)) {
    return -1;
  }
  const double b = v * t, k = .5 * a * t * t, y = x + b / 5,
               z = x + 2 * b / 5 + k / 10;
  const bool desc = x >= y && y >= z && z >= 0,
             asc = x <= y && y <= z && z <= 0;
  if (!desc && !asc) {
    return 0;
  }
  const double values[6] = {x,
                            b,
                            k,
                            -10 * x - 6 * b - 3 * k,
                            15 * x + 8 * b + 3 * k,
                            -6 * x - 3 * b - k};
  if (!std::all_of(values, values + 6,
                   [](double n) { return std::isfinite(n); })) {
    return -1;
  }
  std::copy(values, values + 6, c);
  return 1;
}
int p18_mm_sample(const double *c, double t, double time, double *pva) {
  if (!c || !pva || !duration(t) || !std::isfinite(time)) {
    return -1;
  }
  if (!std::all_of(c, c + 6, [](double n) { return std::isfinite(n); })) {
    return -1;
  }
  if (time >= t) {
    std::fill(pva, pva + 3, 0.0);
    return 1;
  }
  const double u = std::max(0.0, time) / t;
  pva[0] = ((((c[5] * u + c[4]) * u + c[3]) * u + c[2]) * u + c[1]) * u + c[0];
  pva[1] =
      ((((5 * c[5] * u + 4 * c[4]) * u + 3 * c[3]) * u + 2 * c[2]) * u + c[1]) /
      t;
  pva[2] =
      (((20 * c[5] * u + 12 * c[4]) * u + 6 * c[3]) * u + 2 * c[2]) / (t * t);
  return 1;
}
int p18_mm_lean(double dt, double hz, double goal, double *state) {
  if (!state || !std::isfinite(dt) || dt <= 0 || dt > .1 ||
      !std::isfinite(hz) || hz < .1 || hz > 30) {
    return -1;
  }
  if (!std::isfinite(goal) || !std::isfinite(state[0]) ||
      !std::isfinite(state[1])) {
    return -1;
  }
  const double w = 6.283185307179586 * hz, k = w * w, d = 2 * w,
               target = std::clamp(goal, -.14, .14);
  const double next =
      (state[1] + dt * k * (target - state[0])) / (1 + dt * d + dt * dt * k);
  state[0] = std::clamp(state[0] + dt * next, -.14, .14);
  state[1] = next;
  if ((state[0] >= .14 && next > 0) || (state[0] <= -.14 && next < 0)) {
    state[1] = 0;
  }
  return 1;
}
