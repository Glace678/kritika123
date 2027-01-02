// 【职责】把独立三维声源编码为三阶 ACN/SN3D Ambisonics 的 16 个真实声道。
// 【输入输出】前、左、上的单位方向和现有声学输出 → W 至第三阶的交错 PCM。
// 【不变量】自有离线单线程导出模式；固定栈空间；不修改历史双耳模式与 ABI。
// 【复核】验证每阶单位能量、方向符号与 16 路逐样本独立回读；不是实体扬声器证据。
#pragma once
#include <algorithm>
#include <array>
#include <cmath>
#include "l167_rt_guards.hpp"

namespace zenith::audio {
class Hoa16 {
public:
  static constexpr unsigned mode = 16;
  static constexpr int monoTo16 = -16; // Explicitly promises a 16 * frames output buffer.

  Hoa16() noexcept { point(1., 0., 0.); }

  bool point(double x, double y, double z) noexcept {
    const double length = std::hypot(std::hypot(x, y), z);
    if (!std::isfinite(length) || length == 0.) {
      return false;
    }
    x /= length;
    y /= length;
    z /= length;
    const double xx = x * x, yy = y * y, zz = z * z;
    const double rt3 = std::sqrt(3.), rt15 = std::sqrt(15.);
    const double k3 = std::sqrt(3. / 8.), k5 = std::sqrt(5. / 8.);
    const std::array<double, 16> next_weights = {
        1.,
        y,
        z,
        x,
        rt3 * x * y,
        rt3 * y * z,
        .5 * (3. * zz - 1.),
        rt3 * x * z,
        .5 * rt3 * (xx - yy),
        k5 * y * (3. * xx - yy),
        rt15 * x * y * z,
        k3 * y * (5. * zz - 1.),
        .5 * z * (5. * zz - 3.),
        k3 * x * (5. * zz - 1.),
        .5 * rt15 * z * (xx - yy),
        k5 * x * (xx - 3. * yy)};
    apply_weights(next_weights);
    return true;
  }

  void encode(const float *stereo, float *output, unsigned frames) noexcept {
    if (frames == 0 || !stereo || !output) {
      return;
    }
    primed_ = true;
    for (unsigned i = 0; i < frames; ++i) {
      if (ramp_remaining_ > 0) {
        step_ramp();
      }
      const double left = stereo[2 * i];
      const double right = stereo[2 * i + 1];
      const double sample = (std::isfinite(left) && std::isfinite(right)) ? .5 * (left + right) : 0.;
      for (unsigned channel = 0; channel < weights.size(); ++channel) {
        output[16 * i + channel] = sanitize_clamp(sample * weights[channel]);
      }
    }
  }

private:
  static constexpr unsigned ramp_samples = 192;

  void apply_weights(const std::array<double, 16> &next_weights) noexcept {
    double max_delta = 0.0;
    if (primed_) {
      for (unsigned c = 0; c < weights.size(); ++c) {
        max_delta = std::max(max_delta, std::abs(next_weights[c] - weights[c]));
      }
    }
    if (!primed_ || max_delta <= 1e-12) {
      weights = next_weights;
      target_weights_ = next_weights;
      weight_steps_.fill(0.0);
      ramp_remaining_ = 0;
      return;
    }
    target_weights_ = next_weights;
    ramp_remaining_ = ramp_samples;
    for (unsigned c = 0; c < weights.size(); ++c) {
      weight_steps_[c] = (target_weights_[c] - weights[c]) / static_cast<double>(ramp_samples);
    }
  }

  void step_ramp() noexcept {
    for (unsigned c = 0; c < weights.size(); ++c) {
      weights[c] += weight_steps_[c];
    }
    --ramp_remaining_;
    if (ramp_remaining_ == 0) {
      weights = target_weights_;
      weight_steps_.fill(0.0);
    }
  }

  std::array<double, 16> weights{};
  std::array<double, 16> target_weights_{};
  std::array<double, 16> weight_steps_{};
  unsigned ramp_remaining_{0};
  bool primed_{false};
};
} // namespace zenith::audio
