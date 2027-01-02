// 【职责】验证 Hoa16 192 样本球谐权重线性斜坡平滑与冷启动逐比特保真度。
// 【输入输出】直接调用 Hoa16 并链接 callback.cpp 的 C ABI，输出单行核验摘要并在断言失败时中止。
// 【线程模型与不变量】单线程确定性回归；零堆分配兼容；验证可平凡拷贝、noexcept 与非法输入保护。
// 【复核】在 -fsanitize=address,undefined 与宿主零分配测试下全绿通过。

#include "hoa16.hpp"

#include <array>
#include <bit>
#include <cmath>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <limits>
#include <type_traits>
#include <vector>

namespace {

using zenith::audio::Hoa16;
using zenith::audio::sanitize_clamp;

static_assert(std::is_trivially_copyable_v<Hoa16>, "Hoa16 must remain trivially copyable");
static_assert(noexcept(Hoa16{}), "Hoa16 constructor must be noexcept");
static_assert(noexcept(std::declval<Hoa16 &>().point(1.0, 0.0, 0.0)), "Hoa16::point must be noexcept");
static_assert(noexcept(std::declval<Hoa16 &>().encode(nullptr, nullptr, 0)),
              "Hoa16::encode must be noexcept");

extern "C" {
int kz_start(unsigned, unsigned) noexcept;
void kz_stop() noexcept;
int kz_scene(double, double, double, double, double) noexcept;
int kz_pcm(const float *, float *, unsigned, int) noexcept;
}

constexpr unsigned kSampleRate = 48000;
constexpr unsigned kRampSamples = 192;
constexpr double kTwoPi = 6.283185307179586476925286766559;

void check(bool condition, const char *label) noexcept {
  if (!condition) {
    std::fprintf(stderr, "l167_hoa16_ramp_test failed: %s\n", label);
    std::abort();
  }
}

bool float_bits_equal(float a, float b) noexcept {
  return std::bit_cast<std::uint32_t>(a) == std::bit_cast<std::uint32_t>(b);
}

std::array<double, 16> static_sn3d(double x, double y, double z) noexcept {
  const double length = std::hypot(std::hypot(x, y), z);
  x /= length;
  y /= length;
  z /= length;
  const double xx = x * x, yy = y * y, zz = z * z;
  const double rt3 = std::sqrt(3.), rt15 = std::sqrt(15.);
  const double k3 = std::sqrt(3. / 8.), k5 = std::sqrt(5. / 8.);
  return {1.,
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
}

void verify_bit_exact_encode(const std::vector<float> &stereo, const std::vector<float> &out16,
                             const std::array<double, 16> &expected_w, unsigned frames,
                             const char *label) noexcept {
  for (unsigned i = 0; i < frames; ++i) {
    const double left = stereo[2 * i];
    const double right = stereo[2 * i + 1];
    const double sample = (std::isfinite(left) && std::isfinite(right)) ? .5 * (left + right) : 0.;
    for (unsigned c = 0; c < 16; ++c) {
      const float expected = sanitize_clamp(sample * expected_w[c]);
      check(float_bits_equal(out16[16 * i + c], expected), label);
    }
  }
}

void test_cold_start_direct() noexcept {
  constexpr unsigned kFrames = 256;
  std::vector<float> stereo(2 * kFrames);
  std::vector<float> out16(16 * kFrames);
  for (unsigned i = 0; i < kFrames; ++i) {
    const float v = 0.45f * std::sin(static_cast<float>(kTwoPi * 440.0 * i / kSampleRate));
    stereo[2 * i] = v;
    stereo[2 * i + 1] = 0.8f * v;
  }

  Hoa16 hoa;
  hoa.encode(nullptr, out16.data(), kFrames);
  hoa.encode(stereo.data(), nullptr, kFrames);
  hoa.encode(stereo.data(), out16.data(), 0);
  check(hoa.point(0.3, -0.7, 0.5), "cold_start direct point 1");
  check(hoa.point(-0.4, 0.6, -0.2), "cold_start direct point 2");
  hoa.encode(stereo.data(), out16.data(), kFrames);

  const auto expected_w = static_sn3d(-0.4, 0.6, -0.2);
  verify_bit_exact_encode(stereo, out16, expected_w, kFrames, "cold_start direct bit exact");
}

void test_cold_start_c_abi() noexcept {
  constexpr unsigned kFrames = 512;
  std::vector<float> mono(kFrames);
  for (unsigned i = 0; i < kFrames; ++i) {
    mono[i] = 0.45f * std::sin(static_cast<float>(kTwoPi * 440.0 * i / kSampleRate));
  }

  std::vector<float> ref_stereo(2 * kFrames);
  check(kz_start(1, kSampleRate) == 1, "c_abi start mode 1");
  check(kz_scene(0.5, -0.4, 0.3, 1.0, 0.0) == 1, "c_abi scene mode 1");
  check(kz_pcm(mono.data(), ref_stereo.data(), kFrames, 1) == 1, "c_abi pcm mode 1");
  kz_stop();

  std::vector<float> out16(16 * kFrames);
  check(kz_start(16, kSampleRate) == 1, "c_abi start mode 16");
  check(kz_scene(0.5, -0.4, 0.3, 1.0, 0.0) == 1, "c_abi scene mode 16");
  check(kz_pcm(mono.data(), out16.data(), kFrames, -16) == 1, "c_abi pcm mode 16");
  kz_stop();

  const auto expected_w = static_sn3d(0.5, -0.4, 0.3);
  verify_bit_exact_encode(ref_stereo, out16, expected_w, kFrames, "cold_start c_abi bit exact");
}

void test_polarity_flip_direct() noexcept {
  constexpr unsigned kFrames = 256;
  std::vector<float> dc(2 * kFrames, 0.5f);
  std::vector<float> out(16 * kFrames, 0.0f);

  Hoa16 hoa;
  check(hoa.point(1.0, 0.0, 0.0), "flip direct init");
  hoa.encode(dc.data(), out.data(), 16);
  check(float_bits_equal(out[16 * 15 + 3], 0.5f), "flip direct pre X");

  check(hoa.point(-1.0, 0.0, 0.0), "flip direct switch");
  hoa.encode(dc.data(), out.data(), kFrames);

  for (unsigned i = 0; i < kRampSamples; ++i) {
    const double expected_w = 1.0 - (2.0 * static_cast<double>(i + 1)) / static_cast<double>(kRampSamples);
    const float expected_x = sanitize_clamp(0.5 * expected_w);
    check(std::abs(out[16 * i + 3] - expected_x) <= 1e-6f, "flip direct linear ramp");
  }
  const auto target_w = static_sn3d(-1.0, 0.0, 0.0);
  for (unsigned i = kRampSamples - 1; i < kFrames; ++i) {
    for (unsigned c = 0; c < 16; ++c) {
      const float expected = sanitize_clamp(0.5 * target_w[c]);
      check(float_bits_equal(out[16 * i + c], expected), "flip direct converged exact");
    }
  }
}

void test_polarity_flip_c_abi_440hz() noexcept {
  constexpr unsigned kBlock = 512;
  std::vector<float> mono_a(kBlock);
  std::vector<float> mono_b(kBlock);
  for (unsigned i = 0; i < kBlock; ++i) {
    mono_a[i] = 0.5f * std::sin(static_cast<float>(kTwoPi * 440.0 * i / kSampleRate));
    mono_b[i] = 0.5f * std::sin(static_cast<float>(kTwoPi * 440.0 * (kBlock + i) / kSampleRate));
  }

  std::vector<float> out_a(16 * kBlock);
  std::vector<float> out_b(16 * kBlock);
  check(kz_start(16, kSampleRate) == 1, "flip c_abi start");
  check(kz_scene(1.0, 0.0, 0.0, 1.0, 0.0) == 1, "flip c_abi scene +X");
  check(kz_pcm(mono_a.data(), out_a.data(), kBlock, -16) == 1, "flip c_abi pcm +X");
  check(kz_scene(-1.0, 0.0, 0.0, 1.0, 0.0) == 1, "flip c_abi scene -X");
  check(kz_pcm(mono_b.data(), out_b.data(), kBlock, -16) == 1, "flip c_abi pcm -X");
  kz_stop();

  double steady_max_diff = 0.0;
  for (unsigned i = 256; i + 1 < kBlock; ++i) {
    steady_max_diff = std::max(steady_max_diff,
                               std::abs(static_cast<double>(out_a[16 * (i + 1) + 3]) -
                                        static_cast<double>(out_a[16 * i + 3])));
  }
  const double boundary_jump =
      std::abs(static_cast<double>(out_b[3]) - static_cast<double>(out_a[16 * (kBlock - 1) + 3]));
  double transition_max_diff = boundary_jump;
  for (unsigned i = 0; i + 1 < kBlock; ++i) {
    transition_max_diff = std::max(transition_max_diff,
                                   std::abs(static_cast<double>(out_b[16 * (i + 1) + 3]) -
                                            static_cast<double>(out_b[16 * i + 3])));
  }

  check(steady_max_diff > 0.01, "flip c_abi non-silent steady signal");
  check(boundary_jump < steady_max_diff * 1.5, "flip c_abi boundary jump smoothed");
  check(transition_max_diff < steady_max_diff * 1.5, "flip c_abi transition max diff smoothed");

  for (unsigned i = kRampSamples; i < kBlock; ++i) {
    const float w_val = out_b[16 * i + 0];
    const float x_val = out_b[16 * i + 3];
    check(float_bits_equal(x_val, -w_val), "flip c_abi post-ramp X == -W");
  }
}

void test_small_blocks_and_retarget() noexcept {
  constexpr unsigned kChunk = 64;
  std::vector<float> dc(2 * kChunk, 0.5f);
  std::vector<float> out(16 * kChunk, 0.0f);

  Hoa16 hoa;
  check(hoa.point(1.0, 0.0, 0.0), "chunk init");
  hoa.encode(dc.data(), out.data(), kChunk);
  check(hoa.point(1.0, 0.0, 0.0), "chunk redundant point");
  hoa.encode(dc.data(), out.data(), kChunk);
  check(float_bits_equal(out[3], 0.5f), "chunk redundant point keeps steady");

  check(hoa.point(-1.0, 0.0, 0.0), "chunk first switch");
  float prev_x = 0.5f;
  for (unsigned b = 0; b < 2; ++b) {
    hoa.encode(dc.data(), out.data(), kChunk);
    for (unsigned i = 0; i < kChunk; ++i) {
      const float cur_x = out[16 * i + 3];
      check(std::abs(cur_x - prev_x) <= 0.006f, "chunk continuous step");
      prev_x = cur_x;
    }
  }
  const double mid_x = prev_x;
  check(mid_x < 0.0 && mid_x > -0.25, "chunk reached 2/3 of first ramp");

  check(hoa.point(0.0, 1.0, 0.0), "chunk mid-ramp retarget to +Y");
  float prev_y = out[16 * (kChunk - 1) + 1];
  for (unsigned b = 0; b < 4; ++b) {
    hoa.encode(dc.data(), out.data(), kChunk);
    for (unsigned i = 0; i < kChunk; ++i) {
      const float cur_x = out[16 * i + 3];
      const float cur_y = out[16 * i + 1];
      check(std::abs(cur_x - prev_x) <= 0.006f, "retarget X no discontinuity");
      check(std::abs(cur_y - prev_y) <= 0.006f, "retarget Y no discontinuity");
      prev_x = cur_x;
      prev_y = cur_y;
    }
  }
  check(float_bits_equal(prev_x, 0.0f), "retarget converged X == 0");
  check(float_bits_equal(prev_y, 0.5f), "retarget converged Y == +0.5");
}

void test_invalid_inputs_and_nan_audio() noexcept {
  constexpr unsigned kFrames = 256;
  std::vector<float> dc(2 * kFrames, 0.5f);
  std::vector<float> out(16 * kFrames, 0.0f);
  const double nan = std::numeric_limits<double>::quiet_NaN();
  const double inf = std::numeric_limits<double>::infinity();

  Hoa16 hoa;
  check(hoa.point(1.0, 0.0, 0.0), "invalid init");
  hoa.encode(dc.data(), out.data(), 16);
  check(!hoa.point(0.0, 0.0, 0.0), "reject zero vector");
  check(!hoa.point(nan, 0.0, 0.0), "reject NaN direction");
  check(!hoa.point(0.0, inf, 0.0), "reject Inf direction");

  check(hoa.point(-1.0, 0.0, 0.0), "start ramp before invalid calls");
  hoa.encode(dc.data(), out.data(), 64);
  const float before_invalid_x = out[16 * 63 + 3];
  check(!hoa.point(0.0, 0.0, 0.0), "mid-ramp reject zero vector");
  check(!hoa.point(nan, nan, nan), "mid-ramp reject NaN");

  std::vector<float> mixed(2 * 128, 0.5f);
  mixed[0] = std::numeric_limits<float>::quiet_NaN();
  mixed[2] = std::numeric_limits<float>::infinity();
  hoa.encode(mixed.data(), out.data(), 128);
  check(float_bits_equal(out[0], 0.0f) && float_bits_equal(out[3], 0.0f), "NaN stereo melts to 0");
  check(float_bits_equal(out[16 + 0], 0.0f) && float_bits_equal(out[16 + 3], 0.0f),
        "Inf stereo melts to 0");
  check(std::abs(out[16 * 2 + 3] - before_invalid_x) < 0.02f, "ramp continued smoothly after NaN");
  check(float_bits_equal(out[16 * 127 + 3], -0.5f), "ramp completed at sample 192 despite NaN audio");
}

} // namespace

int main() {
  test_cold_start_direct();
  test_cold_start_c_abi();
  test_polarity_flip_direct();
  test_polarity_flip_c_abi_440hz();
  test_small_blocks_and_retarget();
  test_invalid_inputs_and_nan_audio();
  std::puts("l167_hoa16_ramp_test: PASS");
  return 0;
}
