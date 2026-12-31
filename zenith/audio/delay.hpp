// 【模块职责】基于传播路径长度逐样本移动分数延迟，向双耳施加球谐合成耳廓和空气衰减。
// 【上游入口与下游输出】预计算声场控制字和单声道母线进入固定环，返回双耳浮点对。负径向速度表示靠近听者。
// 【线程模型与不变量】仅音频线程可写。插值读取当前和过去样本，延迟缓冲由音频启动前静态分配。
// 【安全修改指南（供人类与轻量 AI 阅读）】用定向脉冲和匀速音调检查延迟与频偏，独立检查环绕和静止信号。

#pragma once

#include "spatial.hpp"
#include "lagrange.hpp"

namespace zenith::audio {

struct Stereo {
    double left;
    double right;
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
        const double value = delay.read(ring, step);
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
    static constexpr unsigned gain_ramp_samples = 192;
    std::array<double, history_size + lag_points - 1> history{};
    unsigned step{};
    Ear left{};
    Ear right{};
    Spatial scene{};
    double current_gain_{1.0};
    double target_gain_{1.0};
    double gain_step_{0.0};
    unsigned gain_ramp_remaining_{0};
    bool primed_{false};

    void advance() noexcept {
        // 到达时间 t 对应的发声时刻为 (c*t-r0)/(c+v)；只沿当前径向外插。
        // 触达近端后不猜测方向翻转，远端超出历史长度前冻结，需宿主重新给出位置。
        double near = 0.25 * sample_rate / sonic;
        if (scene.radial > 0.0) {
            near = lag_center;
        }
        const double far = history_size - lag_points - 40.0;
        const auto next = scene.propagation + scene.radial;
        scene.propagation = std::clamp(next, near, far);
        const auto distance = scene.propagation * sonic / sample_rate;
        if (scene.propagation == next) {
            scene.air_keep *= scene.air_step;
        } else {
            scene.air_keep = std::exp(-0.004 * distance);
            scene.radial = 0.0;
        }
        scene.air = 1.0 - scene.air_keep;
        scene.distance_gain = 1.0 / std::max(1.0, distance);
        target_gain_ = scene.distance_gain;
        if (gain_ramp_remaining_ == 0) {
            current_gain_ = target_gain_;
        } else {
            gain_step_ = (target_gain_ - current_gain_) / static_cast<double>(gain_ramp_remaining_);
        }
        retime();
    }

    void retime() noexcept {
        left.set(scene.propagation + std::max(0.0, -scene.lead));
        right.set(scene.propagation + std::max(0.0, scene.lead));
    }

public:
    void set(const Spatial& value) noexcept {
        scene = value;
        target_gain_ = value.distance_gain;
        if (!primed_ || std::abs(target_gain_ - current_gain_) <= 1e-9) {
            current_gain_ = target_gain_;
            gain_step_ = 0.0;
            gain_ramp_remaining_ = 0;
        } else {
            gain_ramp_remaining_ = gain_ramp_samples;
            gain_step_ = (target_gain_ - current_gain_) / static_cast<double>(gain_ramp_samples);
        }
        retime();
    }

    Stereo push(double mono) noexcept {
        primed_ = true;
        history[step] = mono;
        if (step < lag_points - 1) {
            history[step + history_size] = mono;
        }
        const auto a = left.render(history.data(), step, scene.left, scene.air);
        const auto b = right.render(history.data(), step, scene.right, scene.air);
        if (gain_ramp_remaining_ > 0) {
            current_gain_ += gain_step_;
            --gain_ramp_remaining_;
            if (gain_ramp_remaining_ == 0) {
                current_gain_ = target_gain_;
                gain_step_ = 0.0;
            }
        }
        const double gain = current_gain_;
        step = (step - 1U) & history_mask;
        if (scene.radial != 0.0) {
            advance();
        }
        return {a * gain, b * gain};
    }
};

}
