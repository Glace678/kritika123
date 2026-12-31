// 【模块职责】从立体声能量包络跟踪节拍，在重拍点恢复环境声，保持撞击通道清晰。
// 【上游入口与下游输出】相位检测器接收背景流，时变拓扑保持状态变量滤波器仅处理背景，不改变独立撞击声。
// 【线程模型与不变量】固定 48 kHz、单消费者。15 ms 平滑下降，至少 110 ms 保持；滤波器为因果结构，有相位延迟。
// 【安全修改指南（供人类与轻量 AI 阅读）】检查失锁、无声和短音频块。修改包络需复测 60–180 BPM、重拍释放和极大输入。

#pragma once

#include "delay.hpp"

namespace zenith::audio {

class Beat {
    double slow{};
    double fast{};
    double period = sample_rate * 0.5;
    double phase{};
    int distance{};
    bool high{};

    void onset() noexcept {
        auto error = phase - std::round(phase);
        if (distance >= sample_rate / 3 && distance <= sample_rate) {
            period += 0.25 * (distance - period);
        }
        period = std::clamp(period + 0.07 * period * error, sample_rate / 3.0, double(sample_rate));
        phase -= 0.7 * error;
        phase -= std::floor(phase);
        distance = 0;
    }

public:
    double bpm() const noexcept {
        return 60.0 * sample_rate / period;
    }

    bool update(Stereo input) noexcept {
        const double energy = input.left * input.left + input.right * input.right;
        fast = flush_denormal(fast + 0.005 * (energy - fast));
        slow = flush_denormal(slow + 0.0002 * (energy - slow));
        ++distance;
        if (distance > 2 * sample_rate) {
            distance = 2 * sample_rate;
        }
        phase += 1.0 / period;
        bool crossing = phase >= 1.0;
        if (crossing) {
            phase -= 1.0;
        }
        bool new_peak = fast > 4.0 * slow + 1e-7;
        if (new_peak && !high && distance > sample_rate / 4) {
            onset();
            crossing = true;
        }
        high = new_peak;
        return crossing;
    }
};

struct Filter {
    double first{};
    double second{};

    double run(double input, double gain, double norm) noexcept {
        const double error = input - second;
        const double band = norm * (first + gain * error);
        const double low = second + gain * band;
        first = flush_denormal(2.0 * band - first);
        second = flush_denormal(2.0 * low - second);
        return low;
    }
};

class Music {
    Beat beat;
    Filter left;
    Filter right;
    int age = -1;
    int rise{};
    double amount{};
    double initial{};
    double gain{};
    double norm{};

    void refresh() noexcept {
        // 15 毫秒下降，控制速率为 6 kHz。闭锁期间无需重复计算正切。
        if (rise > 0) {
            amount = 1.0 - rise / 240.0;
        } else {
            const double progress = std::min(1.0, age / 720.0);
            amount = initial + (1.0 - initial) * progress * progress * (3.0 - 2.0 * progress);
        }
        const double cutoff = 340.0 + (16000.0 - 340.0) * (1.0 - amount);
        gain = std::tan(pi * cutoff / sample_rate);
        norm = 1.0 / (1.0 + gain * (gain + std::sqrt(2.0)));
    }

public:
    void accent() noexcept {
        initial = amount;
        rise = 0;
        age = 0;
    }

    double current() const noexcept {
        return amount;
    }

    double bpm() const noexcept {
        return beat.bpm();
    }

    Stereo push(Stereo input) noexcept {
        bool downbeat = beat.update(input);
        if (age < 0) {
            return input;
        }
        if (downbeat && age >= 6000 && !rise) {
            rise = 1;
        }
        if (rise == 240) {
            age = -1;
            rise = 0;
            amount = 0;
            return input;
        }
        if (rise || (age <= 720 && age % 8 == 0)) {
            refresh();
        }
        if (rise) {
            ++rise;
        }
        ++age;
        double dry = 1.0 - amount;
        return {dry * input.left + amount * left.run(input.left, gain, norm),
                dry * input.right + amount * right.run(input.right, gain, norm)};
    }
};

}
