// 【模块职责】从实际已播放的双声道 PCM 取 10–300 Hz 能量，反相左右声道也不会互相抵消。
// 【上下游】48 kHz → 八阶抗混叠低通 → 800 Hz → 64 点 Hann STFT 三段 → 可选强弱马达建议。
// 【不变量】缓存与 DFT 核固定，40 ms 一次输出；静音与强度由机主选，不直接访问设备。
// 【修改指南】64 点若直接对 48 kHz 做变换，每格 750 Hz，分不出三个区间；务必保留降采样。
#pragma once
#include <algorithm>
#include <cstdint>

#include "p18_filters.hpp"

namespace zenith::acoustic18 {
struct Downsample {
    std::array<Biquad, 4> low{};
    Biquad high;
    Downsample() noexcept {
        for (int k = 0; k < 4; k++) {
            double q = .5 / std::cos((2 * k + 1) * 3.141592653589793 / 16);
            low[k].set(325., q, false);
        }
        high.set(8., .7071067811865475, true, 800.);
    }
    double feed(double x) noexcept {
        for (auto& q : low) {
            x = q.run(x);
        }
        return x;
    }
};
class SpectralTouch {
    static constexpr unsigned n = 64, bins = 24;
    std::array<Downsample, 2> down{};
    std::array<std::array<double, n>, 2> history{};
    std::array<std::array<float, n>, bins> cosine{}, sine{};
    std::array<double, n> win{};
    double norm2{}, sumWindow{};
    unsigned pos{}, written{}, hop{}, decimator{};
    void analyse() noexcept {
        std::array<double, 2> mean{};
        for (unsigned j = 0; j < n; j++) {
            unsigned p = (pos + j) % n;
            for (unsigned ch = 0; ch < 2; ch++) {
                mean[ch] += win[j] * history[ch][p] / sumWindow;
            }
        }
        std::array<double, 3> power{};
        for (unsigned k = 0; k < bins; k++) {
            double real[2]{}, imag[2]{};
            for (unsigned j = 0; j < n; j++) {
                unsigned p = (pos + j) % n;
                for (unsigned ch = 0; ch < 2; ch++) {
                    double x = (history[ch][p] - mean[ch]) * win[j];
                    real[ch] += x * cosine[k][j];
                    imag[ch] += x * sine[k][j];
                }
            }
            double hz = (k + 1) * 12.5;
            unsigned b = 0;
            if (hz >= 60) {
                b = 1;
            }
            if (hz >= 160) {
                b = 2;
            }
            for (unsigned ch = 0; ch < 2; ch++) {
                power[b] += (real[ch] * real[ch] + imag[ch] * imag[ch]) / (n * norm2);
            }
        }
        for (unsigned b = 0; b < 3; b++) {
            raw[b] = std::sqrt(power[b]);
            const double follow = raw[b] > envelope[b] ? .865 : .283;
            envelope[b] = zenith::audio::flush_denormal(envelope[b] + follow * (raw[b] - envelope[b]));
        }
        ++frames;
    }

   public:
    std::array<double, 3> raw{}, envelope{};
    std::uint64_t frames{};
    SpectralTouch() noexcept {
        constexpr double tau = 6.283185307179586;
        for (unsigned j = 0; j < n; j++) {
            win[j] = .5 - .5 * std::cos(tau * j / n);
            sumWindow += win[j];
            norm2 += win[j] * win[j];
            for (unsigned k = 0; k < bins; k++) {
                double angle = tau * (k + 1) * j / n;
                cosine[k][j] = float(std::cos(angle));
                sine[k][j] = float(std::sin(angle));
            }
        }
    }
    void feed(double l, double r) noexcept {
        double a = down[0].feed(l), b = down[1].feed(r);
        if (++decimator != 60) {
            return;
        }
        decimator = 0;
        history[0][pos] = down[0].high.run(a);
        history[1][pos] = down[1].high.run(b);
        pos = (pos + 1) % n;
        written = std::min(n, written + 1);
        if (++hop == n / 2) {
            hop = 0;
            if (written == n) {
                analyse();
            }
        }
    }
};
}  // namespace zenith::acoustic18
