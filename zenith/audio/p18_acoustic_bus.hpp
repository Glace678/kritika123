// 【模块职责】对单声源已产生的立体声块做平滑遮挡、有限早反射，并抓取同一最终输出的触觉频谱。
// 【上下游】控制侧只在块间提交几何结果；独立的终端/工坊宿主显式启用，不挂接游戏进程。
// 【不变量】禁用时旧 PCM 完全旁通；不混用不同声源位置，不申请马达或音频设备权限。
// 【修改指南】声学实验必须保留未遮挡参考轨，上传的是自产实验数据而非游戏原音效。
#pragma once
#include "l167_rt_guards.hpp"
#include <algorithm>
#include <cmath>
#include "p18_haptics.hpp"
#include "p18_paths.hpp"

namespace zenith::acoustic18 {
class RoomBus {
    static constexpr unsigned ring = 8192;
    static constexpr unsigned ring_mask = ring - 1;
    static_assert((ring & (ring - 1)) == 0);
    std::array<ThreeBand, 2> bands{};
    std::array<zenith::audio::DcBlocker, 2> dc_block{};
    std::array<std::array<float, ring>, 2> delay{};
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
        return zenith::audio::sanitize_clamp(dc_block[ch].process(mixed));
    }

   public:
    Mesh mesh;
    Result result{};
    SpectralTouch touch;
    double intensity{};
    bool ready{};
    bool geometry(const double* points, unsigned nv, const Index* tris, unsigned nt) noexcept {
        ready = mesh.build(points, nv, tris, nt);
        return ready;
    }
    bool scene(V source, V ear, unsigned rays, double spread) noexcept {
        double direct = norm(source - ear);
        if (!ready || !valid(source) || !valid(ear) || !(direct >= .25 && direct <= 90.) ||
            rays < 1 || rays > 8 || !(spread >= 0. && spread <= 1.)) {
            return false;
        }
        result = solve(mesh, source, ear, rays, spread);
        return true;
    }
    void process(float* stereo, unsigned n) noexcept {
        if (!ready || !result.rays || !stereo) {
            return;
        }
        constexpr double glide = .001040582;
        double raw = (result.echo.meters - result.direct) * 48000. / sound_speed;
        if (!std::isfinite(raw)) {
            raw = 1.;
        }
        double target = std::clamp(raw, 1., double(ring - 2));
        for (unsigned j = 0; j < n; j++) {
            for (unsigned b = 0; b < 3; b++) {
                smoothed[b] += glide * (result.gain[b] - smoothed[b]);
            }
            echoMix += glide * (result.echo.gain - echoMix);
            echoDelay += glide * (target - echoDelay);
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
        out[0] = result.direct;
        out[1] = result.around;
        out[2] = result.blocked;
        out[3] = result.rays;
        for (unsigned i = 0; i < 3; i++) {
            out[4 + i] = result.gain[i];
            out[10 + i] = touch.raw[i];
            out[13 + i] = touch.envelope[i];
        }
        out[7] = result.echo.meters;
        out[8] = result.echo.gain;
        out[9] = double(touch.frames);
        out[16] =
            intensity * std::clamp(3. * (touch.envelope[0] + .28 * touch.envelope[1]), 0., 1.);
        out[17] =
            intensity * std::clamp(3. * (.72 * touch.envelope[1] + touch.envelope[2]), 0., 1.);
        out[18] = result.corner.x;
        out[19] = result.corner.y;
        out[20] = result.corner.z;
        out[21] = result.visits;
        return true;
    }
};
}  // namespace zenith::acoustic18
