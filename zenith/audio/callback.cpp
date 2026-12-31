// 【模块职责】将开放混音器接入自有 C 接口，提供显式汇入、解绑和独立单声源路径。
// 【上游入口与下游输出】宿主先停流配置，再调用已提供的 P11
// 注册函数。输入由宿主提供，绝不加载、修改或查找游戏模块。
// 【线程模型与不变量】仅控制线程初始化和发布，音频线程只通过注册回调处理；读统计与换模式前需暂停调用。
// 【安全修改指南（供人类与轻量 AI 阅读）】在独立进程验证单声道、立体声和解绑，Win32 必须核对 stdcall
// 参数个数。不要把混音后总线反解成单声源。

#include "bus.hpp"
#include "hoa16.hpp"
#include "p18_acoustic_bus.hpp"
#include <memory>
#include <optional>
#include <new>

namespace {

using namespace zenith::audio;
#if defined(_WIN32)
using ReadPcm = void(__stdcall *)(const float *, float *, std::uint32_t, int, int);
using Registrar = void(__stdcall *)(ReadPcm);
#else
using ReadPcm = void (*)(const float *, float *, std::uint32_t, int, int);
using Registrar = void (*)(ReadPcm);
#endif
std::optional<Mixer> bus;
std::optional<Hoa16> hoa;
std::unique_ptr<zenith::acoustic18::RoomBus> acoustic;
Registrar attached{};
Mode selected = Mode::pass;

void forward(const float *input, float *out, std::uint32_t frames, int channels, int target) noexcept {
  if (bus) {
    bus->process(input, out, frames, channels, target);
  }
}
#if defined(_WIN32)
void __stdcall callback(const float *input, float *output, unsigned frames, int channels,
                        int target) noexcept {
  forward(input, output, frames, channels, target);
}
#else
constexpr ReadPcm callback = forward;
#endif

} // namespace

#if !defined(_WIN32)
#pragma GCC visibility push(default)
#endif

extern "C" int kz_start(unsigned mode, unsigned rate) noexcept {
  if (attached || rate != sample_rate || (mode > unsigned(Mode::music) && mode != Hoa16::mode)) {
    return 0;
  }
  acoustic.reset();
  hoa.reset();
  if (mode == Hoa16::mode) {
    hoa.emplace();
  }
  selected = hoa ? Mode::source : static_cast<Mode>(mode);
  bus.emplace(selected);
  return 1;
}

extern "C" int kz_attach(Registrar registrar) noexcept {
  if (!bus || attached || !registrar || selected == Mode::source || selected == Mode::impact_pair) {
    return 0;
  }
  attached = registrar;
  registrar(callback);
  return 1;
}

extern "C" void kz_stop() noexcept {
  if (attached) {
    attached(nullptr);
    attached = nullptr;
  }
  acoustic.reset();
  bus.reset();
  hoa.reset();
  selected = Mode::pass;
}

extern "C" int kz_scene(double front, double left, double up, double meters, double speed) noexcept {
  if (!bus || (selected != Mode::source && selected != Mode::impact)) {
    return 0;
  }
  Control event;
  event.type = Kind::scene;
  if (!bus->head.configure(event.spatial, {front, left, up}, meters, speed)) {
    return 0;
  }
  if (!hoa) {
    return bus->events.push(event);
  }
  auto next = *hoa;
  if (!next.point(front, left, up) || !bus->events.push(event)) {
    return 0;
  }
  *hoa = next;
  return 1;
}

extern "C" int kz_strike(unsigned surface, double impulse, unsigned combo, unsigned breaking) noexcept {
  if (!bus || selected != Mode::impact || breaking > 1) {
    return 0;
  }
  Control event;
  event.type = Kind::strike;
  if (!event.hit.tune(surface, impulse, combo, breaking == 1)) {
    return 0;
  }
  return bus->events.push(event);
}

// 由调用者显式初始化的独立空间声源；保留历史启动编号和回调布局。
static int start_spatial(unsigned rate, bool reflects) noexcept {
  if (attached || rate != sample_rate) {
    return 0;
  }
  // 两条历史只在显式启动时申请，不能在供样回调内申请。
  auto space = std::unique_ptr<PairSpace>(new (std::nothrow) PairSpace);
  if (!space) {
    return 0;
  }
  std::unique_ptr<EchoSpace> reflected;
  if (reflects) {
    reflected.reset(new (std::nothrow) EchoSpace);
    if (!reflected) {
      return 0;
    }
  }
  acoustic.reset();
  hoa.reset();
  selected = Mode::impact_pair;
  bus.emplace(selected, std::move(space), std::move(reflected));
  return 1;
}

extern "C" int kz_start_pair(unsigned rate) noexcept { return start_spatial(rate, false); }

extern "C" int kz_start_reflection(unsigned rate) noexcept { return start_spatial(rate, true); }

static int spatial_strike(unsigned lane, double front, double left, double up, double meters, double speed,
                          unsigned surface, double impulse, unsigned combo, unsigned breaking) noexcept {
  if (!bus || selected != Mode::impact_pair || breaking > 1) {
    return 0;
  }
  Control event;
  event.type = Kind::strike_at;
  event.lane = lane;
  if (!bus->head.configure(event.spatial, {front, left, up}, meters, speed) ||
      !event.hit.tune(surface, impulse, combo, breaking == 1)) {
    return 0;
  }
  return bus->events.push(event);
}
extern "C" int kz_strike_at(unsigned lane, double front, double left, double up, double meters,
                            double speed, unsigned surface, double impulse, unsigned combo,
                            unsigned breaking) noexcept {
  return lane < 2 ? spatial_strike(lane, front, left, up, meters, speed, surface, impulse, combo, breaking)
                  : 0;
}

extern "C" int kz_reflect_at(unsigned lane, double front, double left, double up, double meters,
                             unsigned surface, double impulse, unsigned combo) noexcept {
  if (lane >= 2 || !bus || !bus->reflection_ready()) {
    return 0;
  }
  return spatial_strike(lane + 2, front, left, up, meters, 0., surface, impulse, combo, 0);
}

extern "C" int kz_accent() noexcept {
  if (!bus || (selected != Mode::music && selected != Mode::impact)) {
    return 0;
  }
  Control event;
  event.type = Kind::beat;
  return bus->events.push(event);
}

extern "C" double kz_read(unsigned index) noexcept {
  if (!bus) {
    return -1;
  }
  return bus->read(index);
}

extern "C" int kz_pcm(const float *input, float *out, unsigned frames, int channels) noexcept {
  if (!bus || attached || !input || !out || frames < 1 || frames > 65536) {
    return 0;
  }
  if (hoa) {
    if (channels != Hoa16::monoTo16 || input == out) {
      return 0;
    }
    std::array<float, 512> stereo{};
    for (unsigned start = 0; start < frames; start += 256) {
      const unsigned block = std::min(256u, frames - start);
      bus->process(input + start, stereo.data(), block, 1, 2);
      if (acoustic) {
        acoustic->process(stereo.data(), block);
      }
      hoa->encode(stereo.data(), out + 16 * start, block);
    }
    return 1;
  }
  const bool mono = selected == Mode::source;
  if ((mono && (channels != 1 || input == out)) || (!mono && channels != 2)) {
    return 0;
  }
  callback(input, out, frames, channels, 2);
  if (acoustic && mono) {
    acoustic->process(out, frames);
  }
  return 1;
}

// 新接口仅用于同一所有者串行调用的普通独立单声源流。提交网格前先停流；不可在音频回调内求几何。
#if defined(_WIN32)
#define P18_SOUND_ABI __stdcall
#else
#define P18_SOUND_ABI
#endif
extern "C" int P18_SOUND_ABI kz_p18_mesh(const double *xyz, unsigned vertices, const std::uint32_t *faces,
                                         unsigned triangles) noexcept {
  if (!bus || attached || selected != Mode::source) {
    return 0;
  }
  // Keep the live room and its filter/delay history until the proposed mesh is complete.
  // Mesh replacement is a control operation, never an allocation in the PCM callback.
  auto next = std::unique_ptr<zenith::acoustic18::RoomBus>(
      new (std::nothrow) zenith::acoustic18::RoomBus{});
  if (!next || !next->geometry(xyz, vertices, faces, triangles)) {
    return 0;
  }
  acoustic = std::move(next);
  return 1;
}
extern "C" int P18_SOUND_ABI kz_p18_scene(const double *source, const double *ear, double yaw,
                                          unsigned rays, double aperture) noexcept {
  if (!acoustic || !source || !ear || !std::isfinite(yaw)) {
    return 0;
  }
  using zenith::acoustic18::V;
  V p{source[0], source[1], source[2]}, q{ear[0], ear[1], ear[2]};
  zenith::acoustic18::Result next{};
  if (!acoustic->solve_scene(p, q, rays, aperture, next)) {
    return 0;
  }
  double c = std::cos(yaw), s = std::sin(yaw);
  if (!kz_scene(c * next.direction.x + s * next.direction.y,
                -s * next.direction.x + c * next.direction.y, next.direction.z, next.direct, 0.)) {
    return 0;
  }
  acoustic->publish_result(next);
  return 1;
}
extern "C" int P18_SOUND_ABI kz_p18_intensity(double value) noexcept {
  if (!acoustic || !(value >= 0. && value <= 1.)) {
    return 0;
  }
  acoustic->set_intensity(value);
  return 1;
}
extern "C" int P18_SOUND_ABI kz_p18_read(double *out, unsigned count) noexcept {
  return acoustic && acoustic->snapshot(out, count);
}

#if !defined(_WIN32)
#pragma GCC visibility pop
#endif
