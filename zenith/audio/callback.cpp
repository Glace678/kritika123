// 【模块职责】将开放混音器接入自有 C 接口，提供显式汇入、解绑和独立单声源路径。
// 【上游入口与下游输出】宿主先停流配置，再调用已提供的 P11 注册函数。输入由宿主提供，绝不加载、修改或查找游戏模块。
// 【线程模型与不变量】仅控制线程初始化和发布，音频线程只通过注册回调处理；读统计与换模式前需暂停调用。
// 【安全修改指南（供人类与轻量 AI 阅读）】在独立进程验证单声道、立体声和解绑，Win32 必须核对 stdcall 参数个数。不要把混音后总线反解成单声源。

#include "bus.hpp"
#include <optional>
#include <new>

namespace {

using namespace zenith::audio;
#if defined(_WIN32)
using ReadPcm = void (__stdcall *)(const float*, float*, std::uint32_t, int, int);
using Registrar = void (__stdcall *)(ReadPcm);
#else
using ReadPcm = void (*)(const float*, float*, std::uint32_t, int, int);
using Registrar = void (*)(ReadPcm);
#endif
std::optional<Mixer> bus;
Registrar attached{};
Mode selected = Mode::pass;

void forward(const float* input, float* out, std::uint32_t frames, int channels, int target) noexcept {
    if (bus) {
        bus->process(input, out, frames, channels, target);
    }
}
#if defined(_WIN32)
void __stdcall callback(const float* input, float* output, unsigned frames, int channels, int target) noexcept {
    forward(input, output, frames, channels, target);
}
#else
constexpr ReadPcm callback = forward;
#endif

}

#if !defined(_WIN32)
#pragma GCC visibility push(default)
#endif

extern "C" int kz_start(unsigned mode, unsigned rate) noexcept {
    if (attached || rate != sample_rate || mode > unsigned(Mode::music)) {
        return 0;
    }
    selected = static_cast<Mode>(mode);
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
    bus.reset();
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
    return bus->events.push(event);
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

#if !defined(_WIN32)
// 只供自有 Linux 本机练习；原宿主的启动编号、导出和回调保持不变。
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
    selected = Mode::impact_pair;
    bus.emplace(selected, std::move(space), std::move(reflected));
    return 1;
}

extern "C" int kz_start_pair(unsigned rate) noexcept {
    return start_spatial(rate, false);
}

extern "C" int kz_start_reflection(unsigned rate) noexcept {
    return start_spatial(rate, true);
}

static int spatial_strike(unsigned lane, double front, double left, double up, double meters,
                            double speed, unsigned surface, double impulse, unsigned combo,
                            unsigned breaking) noexcept {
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
    return lane < 2 ? spatial_strike(lane, front, left, up, meters, speed, surface, impulse, combo, breaking) : 0;
}

extern "C" int kz_reflect_at(unsigned lane, double front, double left, double up, double meters,
                             unsigned surface, double impulse, unsigned combo) noexcept {
    if (lane >= 2 || !bus || !bus->reflection_ready()) {
        return 0;
    }
    return spatial_strike(lane + 2, front, left, up, meters, 0., surface, impulse, combo, 0);
}

#endif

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

extern "C" int kz_pcm(const float* input, float* out, unsigned frames, int channels) noexcept {
    if (!bus || attached || !input || !out || frames < 1 || frames > 65536) {
        return 0;
    }
    const bool mono = selected == Mode::source;
    if ((mono && (channels != 1 || input == out)) || (!mono && channels != 2)) {
        return 0;
    }
    callback(input, out, frames, channels, 2);
    return 1;
}

#if !defined(_WIN32)
#pragma GCC visibility pop
#endif
