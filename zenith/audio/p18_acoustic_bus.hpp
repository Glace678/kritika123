// 【模块职责】对单声源已产生的立体声块做平滑遮挡、有限早反射，并抓取同一最终输出的触觉频谱。
// 【上下游】控制侧只在块间提交几何结果；独立的终端/工坊宿主显式启用，不挂接游戏进程。
// 【不变量】禁用时旧 PCM 完全旁通；不混用不同声源位置，不申请马达或音频设备权限。
// 【修改指南】声学实验必须保留未遮挡参考轨，上传的是自产实验数据而非游戏原音效。
#pragma once
#include "l167_rt_guards.hpp"
#include <atomic>
#include "p18_haptics.hpp"
#include "p18_paths.hpp"

namespace zenith::acoustic18 {
class RoomBus {
    static_assert(std::atomic<unsigned>::is_always_lock_free);
    static_assert(std::atomic<double>::is_always_lock_free);
    static constexpr unsigned ring = 8192;
    static constexpr unsigned ring_mask = ring - 1;
    static_assert((ring & (ring - 1)) == 0);
    std::array<ThreeBand, 2> bands{};
    std::array<zenith::audio::DcBlocker, 2> dc_block{};
    std::array<std::array<float, ring>, 2> delay{};
    std::array<Result, 2> slots_{};
    std::atomic<unsigned> active_slot_{0};
    Bands smoothed{1., 1., 1.};
    double echoMix{}, echoDelay{1.};
    unsigned pos{};

    float process_channel(unsigned ch, float raw, unsigned whole, double fraction) noexcept {
        double sample = raw;
        if (!std::isfinite(sample)) {
            sample = 0.0;
        }
        delay[ch][pos] = static_cast<float>(sample);
        unsigned p = (pos + ring - whole) & ring_mask, q = (p + ring - 1) & ring_mask;
        double reflected = delay[ch][p] * (1 - fraction) + delay[ch][q] * fraction;
        double mixed = bands[ch].run(sample, smoothed) + echoMix * reflected;
        if (!std::isfinite(mixed)) {
            bands[ch].reset();
            dc_block[ch].reset();
            return 0.0f;
        }
        return zenith::audio::limit(dc_block[ch].process(mixed));
    }

   public:
    Mesh mesh;
    SpectralTouch touch;
    std::atomic<double> intensity{0.0};
    bool ready{};
    bool geometry(const double* points, unsigned nv, const Index* tris, unsigned nt) noexcept {
        ready = mesh.build(points, nv, tris, nt);
        return ready;
    }
    bool solve_scene(V source, V ear, unsigned rays, double spread, Result& out) const noexcept {
        double direct = norm(source - ear);
        if (!ready || !valid(source) || !valid(ear) || !(direct >= .25 && direct <= 90.) ||
            rays < 1 || rays > 8 || !(spread >= 0. && spread <= 1.)) {
            return false;
        }
        out = solve(mesh, source, ear, rays, spread);
        return true;
    }
    void publish_result(const Result& next) noexcept {
        const unsigned slot = 1u - active_slot_.load(std::memory_order_relaxed);
        slots_[slot] = next;
        active_slot_.store(slot, std::memory_order_release);
    }
    const Result& current_result() const noexcept {
        return slots_[active_slot_.load(std::memory_order_acquire)];
    }
    void set_intensity(double value) noexcept {
        intensity.store(value, std::memory_order_relaxed);
    }
    bool scene(V source, V ear, unsigned rays, double spread) noexcept {
        Result next{};
        if (!solve_scene(source, ear, rays, spread, next)) {
            return false;
        }
        publish_result(next);
        return true;
    }
    void process(float* stereo, unsigned n) noexcept {
        const zenith::audio::ScopedDenormalGuard denormal_guard{};
        const Result& active = current_result();
        if (!ready || !active.rays || !stereo) {
            return;
        }
        constexpr double glide = .001040582;
        const bool has_echo = std::isfinite(active.echo.gain) && active.echo.gain > 0.0 &&
                              std::isfinite(active.echo.meters) && active.echo.meters > active.direct;
        double target = 1.0;
        if (has_echo) {
            double raw = (active.echo.meters - active.direct) * 48000. / sound_speed;
            if (!std::isfinite(raw)) {
                raw = 1.0;
            }
            target = std::clamp(raw, 1.0, double(ring - 2));
        }
        const double target_mix = has_echo ? active.echo.gain : 0.0;
        for (unsigned j = 0; j < n; j++) {
            for (unsigned b = 0; b < 3; b++) {
                smoothed[b] =
                    zenith::audio::flush_denormal(smoothed[b] + glide * (active.gain[b] - smoothed[b]));
            }
            if (has_echo) {
                if (echoMix < 1e-5) {
                    echoDelay = target;
                } else {
                    echoDelay += glide * (target - echoDelay);
                }
            }
            echoMix = zenith::audio::flush_denormal(echoMix + glide * (target_mix - echoMix));
            if (!std::isfinite(echoDelay)) {
                echoDelay = 1.0;
            }
            echoDelay = std::clamp(echoDelay, 1.0, double(ring - 2));
            unsigned whole = static_cast<unsigned>(echoDelay);
            double fraction = echoDelay - whole;
            for (unsigned ch = 0; ch < 2; ch++) {
                auto& x = stereo[2 * j + ch];
                x = process_channel(ch, x, whole, fraction);
            }
            pos = (pos + 1) & ring_mask;
            touch.feed(stereo[2 * j], stereo[2 * j + 1]);
        }
    }
    bool snapshot(double* out, unsigned size) const noexcept {
        if (!out || size < 22 || !ready) {
            return false;
        }
        const Result& active = current_result();
        const double gain = intensity.load(std::memory_order_relaxed);
        out[0] = active.direct;
        out[1] = active.around;
        out[2] = active.blocked;
        out[3] = active.rays;
        for (unsigned i = 0; i < 3; i++) {
            out[4 + i] = active.gain[i];
            out[10 + i] = touch.raw[i];
            out[13 + i] = touch.envelope[i];
        }
        out[7] = active.echo.meters;
        out[8] = active.echo.gain;
        out[9] = double(touch.frames);
        out[16] =
            gain * std::clamp(3. * (touch.envelope[0] + .28 * touch.envelope[1]), 0., 1.);
        out[17] =
            gain * std::clamp(3. * (.72 * touch.envelope[1] + touch.envelope[2]), 0., 1.);
        out[18] = active.corner.x;
        out[19] = active.corner.y;
        out[20] = active.corner.z;
        out[21] = active.visits;
        return true;
    }
};
}  // namespace zenith::acoustic18
