// 【模块职责】基于传播路径长度逐样本移动分数延迟，向双耳施加球谐合成耳廓和空气衰减。
// 【上游入口与下游输出】预计算声场控制字和单声道母线进入固定环，返回双耳浮点对。负径向速度表示靠近听者。
// 【线程模型与不变量】仅音频线程可写。插值读取当前和过去样本，延迟缓冲由音频启动前静态分配。
// 【安全修改指南（供人类与轻量 AI 阅读）】用定向脉冲和匀速音调检查延迟与频偏，独立检查环绕和静止信号。

#pragma once

#include "spatial.hpp"

namespace zenith::audio {

struct Stereo {
    double left;
    double right;
};

struct FixedDelay {
    int floor{};
    Response weight{};

    void prepare(double delay) noexcept {
        floor = static_cast<int>(delay);
        const auto phase = delay - floor;
        const auto low = phase - 1.0;
        const auto high = phase - 2.0;
        const auto first = phase + 1.0;
        weight[0] = -phase * low * high / 6.0;
        weight[1] = first * low * high * 0.5;
        weight[2] = -first * phase * high * 0.5;
        weight[3] = first * phase * low / 6.0;
    }
};

class Ear {
    Response past{};
    double smooth{};
    FixedDelay delay{};

public:
    void set(double count) noexcept {
        delay.prepare(count);
    }

    double render(const double* ring, unsigned step, const Response& taps, double air) noexcept {
        const unsigned source = step - static_cast<unsigned>(delay.floor) + 1;
        double value = 0;
        for (unsigned index = 0; index < 4; ++index) {
            value += delay.weight[index] * ring[(source - index) & 16383U];
        }
        past[3] = past[2];
        past[2] = past[1];
        past[1] = past[0];
        past[0] = value;
        double filtered = 0;
        for (int index = 0; index < 4; ++index) {
            filtered += taps[index] * past[index];
        }
        smooth = filtered + air * (smooth - filtered);
        if (std::abs(smooth) < 1e-24) {
            smooth = 0.0;
        }
        return smooth;
    }
};

class Binaural {
    std::array<double, 16384> history{};
    unsigned step{};
    Ear left{};
    Ear right{};
    Spatial scene{};

    void retime() noexcept {
        left.set(scene.propagation + std::max(0.0, -scene.lead));
        right.set(scene.propagation + std::max(0.0, scene.lead));
    }

public:
    void set(const Spatial& value) noexcept {
        scene = value;
        retime();
    }

    Stereo push(double mono) noexcept {
        history[step] = mono * scene.distance_gain;
        const auto a = left.render(history.data(), step, scene.left, scene.air);
        const auto b = right.render(history.data(), step, scene.right, scene.air);
        step = (step + 1U) & 16383U;
        if (scene.radial != 0.0) {
            scene.propagation = std::clamp(scene.propagation + scene.radial, 2.0, 16320.0);
            retime();
        }
        return {a, b};
    }
};

}
