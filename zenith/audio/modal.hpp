// 【模块职责】把冲量转换为稳定的衰减振型，避免机械重放，按材质与连击缩放音色。
// 【上游入口与下游输出】由控制线程计算极点和力度；回调对同一击发分量递推，破韧时增加 55 Hz 和高频尾音。
// 【线程模型与不变量】极点半径都小于一；所有模态及尾音槽在回调前就绪。超额激励明确拒绝，不在回调分配。
// 【安全修改指南（供人类与轻量 AI 阅读）】参数是开放混音器的创作预设，不是原游戏素材。调整阻尼后复核极点、首帧、衰减尾和限幅。

#pragma once

#include "spatial.hpp"

namespace zenith::audio {

struct Material {
    double base;
    double damping;
    double spread;
};

// 前四个为身体、板甲、玻璃、冰。其后为石、水、木、雪、格栅、沙。
constexpr Material surfaces[] = {
    {174, 36, 1.05}, {492, 11, 1.14}, {1132, 17, 1.22}, {827, 21, 1.30},
    {338, 25, 1.11}, {615, 58, 1.23}, {267, 29, 1.17}, {193, 63, 1.18},
    {586, 13, 1.26}, {312, 69, 1.31}
};

struct Coefficient {
    double first{};
    double second{};
    double initial{};
};

struct Strike {
    std::array<Coefficient, 6> modes{};
    bool accent{};
    unsigned count{};

    void add(double frequency, double damping, double level) noexcept {
        const auto radius = std::exp(-damping / sample_rate);
        const auto phase = 2.0 * pi * frequency / sample_rate;
        auto& recurrence = modes[count++];
        recurrence.first = 2.0 * radius * std::cos(phase);
        recurrence.second = -radius * radius;
        recurrence.initial = level * std::sin(phase);
    }

    bool tune(unsigned surface, double impulse, unsigned combo, bool breaking) noexcept {
        if (surface >= std::size(surfaces) || !(impulse > 0 && impulse <= 10000)) {
            return false;
        }
        const Material material = surfaces[surface];
        const double gain = 0.18 * impulse / (2.0 + impulse);
        const double pitch = std::exp2(std::min(12U, combo) / 12.0);
        const double base = pitch * material.base;
        count = 0;
        accent = breaking;
        add(base, material.damping, gain);
        add(base * material.spread * 1.8, material.damping * 1.7, gain * 0.55);
        add(base * material.spread * 2.9, material.damping * 2.2, gain * 0.30);
        add(base * material.spread * 4.5, material.damping * 3.7, gain * 0.15);
        if (breaking) {
            add(55, 18, gain);
            add(base * 5.427, material.damping * 1.83, gain * 0.37);
        }
        return true;
    }
};

class Voice {
    Strike strike{};
    std::array<double, 6> current{};
    std::array<double, 6> prior{};
    int remaining{};

public:
    bool active() const noexcept {
        return remaining > 0;
    }

    void trigger(const Strike& hit) noexcept {
        strike = hit;
        remaining = 2 * sample_rate;
        for (unsigned index = 0; index < hit.count; ++index) {
            current[index] = strike.modes[index].initial;
            prior[index] = 0;
        }
    }

    double next() noexcept {
        if (!remaining) {
            return 0;
        }
        --remaining;
        double sum = 0;
        for (unsigned index = 0; index < strike.count; ++index) {
            const auto& pole = strike.modes[index];
            const double sample = current[index];
            const double next = pole.first * sample + pole.second * prior[index];
            prior[index] = sample;
            current[index] = next;
            sum += sample;
        }
        return sum;
    }
};

}
