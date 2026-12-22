// 【模块职责】由种子和时间推进角色眼神提示。
// 【上游入口与下游输出】界面调用开始与步进函数读取当前提示。
// 【线程模型与不变量】所有持久状态属于调用方传入的提示对象。
// 【安全修改指南（供人类与轻量 AI 阅读）】以同一初值和时间步复核可重复轨迹。
// 固定种子只用于表现层的眨眼间隔；外部输入是美术参数，不是人体生理测量。
#include "zenith_ground_v2.h"
#include <algorithm>
#include <cmath>
namespace {
double interval(KzgCues &s) {
  uint32_t v = s.rng;
  v ^= v << 13;
  v ^= v >> 17;
  v ^= v << 5;
  s.rng = v;
  const double u = (v + .5) / 4294967296.;
  return -3.8 * std::log(u);
}
double follow(double old, double goal, double dt, double tau) {
  return goal + (old - goal) * std::exp(-dt / tau);
}
} // namespace
extern "C" void kzg_cues_start(KzgCues *s, uint32_t seed) {
  if (!s) {
    return;
  }
  *s = {};
  s->rng = seed ? seed : 1;
  s->last = -2;
  s->next = interval(*s);
}
extern "C" int kzg_cues_step(KzgCues *s, double dt, double bpm, double yaw) {
  if (!s || !s->rng || !std::isfinite(dt) || !std::isfinite(bpm) ||
      !std::isfinite(yaw) || dt <= 0 || dt > .1 || bpm < 65 || bpm > 165) {
    return 0;
  }
  s->t += dt;
  s->phase += dt * (.18 + (bpm - 65) * .0038) * 6.283185307179586;
  s->breath =
      std::sin(s->phase) + .28 * std::sin(2 * s->phase - 1.047197551196598);
  if (s->t >= s->next) {
    s->last = s->next;
    s->next = s->last + .155 + interval(*s);
    s->blinks++;
  }
  const double age = s->t - s->last;
  s->blink =
      age < .045 ? age / .045 : std::clamp(1 - (age - .045) / .11, 0., 1.);
  s->eye = follow(s->eye, std::clamp(.45 * yaw, -35., 35.), dt, .06);
  s->neck = follow(s->neck, std::clamp(.35 * yaw, -55., 55.), dt, .15);
  s->chest = follow(s->chest, std::clamp(.2 * yaw, -25., 25.), dt, .25);
  return 1;
}
