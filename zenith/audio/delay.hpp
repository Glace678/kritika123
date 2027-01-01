// 【模块职责】基于传播路径长度逐样本移动分数延迟，向双耳施加球谐合成耳廓和空气衰减。
// 【上游入口与下游输出】预计算声场控制字和单声道母线进入固定环，返回双耳浮点对。负径向速度表示靠近听者。
// 【线程模型与不变量】仅音频线程可写。插值读取当前和过去样本，延迟缓冲由音频启动前静态分配。
// 【安全修改指南（供人类与轻量 AI 阅读）】用定向脉冲和匀速音调检查延迟与频偏，独立检查环绕和静止信号。

#pragma once

#include "spatial.hpp"
#include "lagrange.hpp"
#include "l167_rt_guards.hpp"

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

    double last() const noexcept {
        return smooth;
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
        smooth = flush_denormal(filtered + air * (smooth - filtered));
        return smooth;
    }
};

inline bool scene_changed(const Spatial& a, const Spatial& b) noexcept {
    constexpr double threshold = 1e-9;
    if (std::abs(a.distance_gain - b.distance_gain) > threshold ||
        std::abs(a.propagation - b.propagation) > threshold ||
        std::abs(a.lead - b.lead) > threshold ||
        std::abs(a.air - b.air) > threshold) {
        return true;
    }
    for (int index = 0; index < 4; ++index) {
        if (std::abs(a.left[index] - b.left[index]) > threshold ||
            std::abs(a.right[index] - b.right[index]) > threshold) {
            return true;
        }
    }
    return false;
}

class Binaural {
    static constexpr unsigned crossfade_samples = 192;
    std::array<double, history_size + lag_points - 1> history{};
    unsigned step{};
    Ear left{};
    Ear right{};
    Spatial scene{};
    double current_gain_{1.0};
    Ear prev_left_{};
    Ear prev_right_{};
    Spatial prev_scene_{};
    double prev_gain_{1.0};
    Stereo residual_{};
    Stereo last_out_{};
    unsigned crossfade_remaining_{0};
    bool primed_{false};

    static void retime_ears(const Spatial& target, Ear& ear_l, Ear& ear_r) noexcept {
        ear_l.set(target.propagation + std::max(0.0, -target.lead));
        ear_r.set(target.propagation + std::max(0.0, target.lead));
    }

    static void advance_scene(Spatial& target, Ear& ear_l, Ear& ear_r, double& gain) noexcept {
        // 到达时间 t 对应的发声时刻为 (c*t-r0)/(c+v)；只沿当前径向外插。
        // 触达近端后不猜测方向翻转，远端超出历史长度前冻结，需宿主重新给出位置。
        double near = 0.25 * sample_rate / sonic;
        if (target.radial > 0.0) {
            near = lag_center;
        }
        const double far = history_size - lag_points - 40.0;
        const auto next = target.propagation + target.radial;
        target.propagation = std::clamp(next, near, far);
        const auto distance = target.propagation * sonic / sample_rate;
        if (target.propagation == next) {
            target.air_keep *= target.air_step;
        } else {
            target.air_keep = std::exp(-0.004 * distance);
            target.radial = 0.0;
        }
        target.air = 1.0 - target.air_keep;
        target.distance_gain = 1.0 / std::max(1.0, distance);
        gain = target.distance_gain;
        retime_ears(target, ear_l, ear_r);
    }

    void advance() noexcept {
        advance_scene(scene, left, right, current_gain_);
    }

    void retime() noexcept {
        retime_ears(scene, left, right);
    }

public:
    void set(const Spatial& value) noexcept {
        if (!primed_) {
            scene = value;
            current_gain_ = value.distance_gain;
            crossfade_remaining_ = 0;
            residual_ = {};
            retime();
            return;
        }
        if (!scene_changed(scene, value)) {
            scene = value;
            current_gain_ = value.distance_gain;
            retime();
            return;
        }
        if (crossfade_remaining_ == 0) {
            prev_left_ = left;
            prev_right_ = right;
            prev_scene_ = scene;
            prev_gain_ = current_gain_;
            residual_ = {};
        } else {
            const double alpha = 1.0 - static_cast<double>(crossfade_remaining_) /
                                           static_cast<double>(crossfade_samples);
            if (alpha >= 0.5) {
                prev_left_ = left;
                prev_right_ = right;
                prev_scene_ = scene;
                prev_gain_ = current_gain_;
            }
            residual_.left = flush_denormal(last_out_.left - prev_left_.last() * prev_gain_);
            residual_.right = flush_denormal(last_out_.right - prev_right_.last() * prev_gain_);
        }
        scene = value;
        current_gain_ = value.distance_gain;
        crossfade_remaining_ = crossfade_samples;
        retime();
    }

    Stereo push(double mono) noexcept {
        primed_ = true;
        history[step] = mono;
        if (step < lag_points - 1) {
            history[step + history_size] = mono;
        }
        const double curr_l = left.render(history.data(), step, scene.left, scene.air) * current_gain_;
        const double curr_r = right.render(history.data(), step, scene.right, scene.air) * current_gain_;
        Stereo out{curr_l, curr_r};
        if (crossfade_remaining_ > 0) {
            const double prev_l = flush_denormal(
                prev_left_.render(history.data(), step, prev_scene_.left, prev_scene_.air) * prev_gain_ +
                residual_.left);
            const double prev_r = flush_denormal(
                prev_right_.render(history.data(), step, prev_scene_.right, prev_scene_.air) * prev_gain_ +
                residual_.right);
            const double alpha = 1.0 - static_cast<double>(crossfade_remaining_) /
                                           static_cast<double>(crossfade_samples);
            const double keep = 1.0 - alpha;
            out.left = flush_denormal(keep * prev_l + alpha * flush_denormal(curr_l));
            out.right = flush_denormal(keep * prev_r + alpha * flush_denormal(curr_r));
            --crossfade_remaining_;
            if (crossfade_remaining_ == 0) {
                residual_ = {};
            } else if (prev_scene_.radial != 0.0) {
                advance_scene(prev_scene_, prev_left_, prev_right_, prev_gain_);
            }
        }
        last_out_ = out;
        step = (step - 1U) & history_mask;
        if (scene.radial != 0.0) {
            advance();
        }
        return out;
    }
};

}
