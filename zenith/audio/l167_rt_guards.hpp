// 【模块职责】提供音频回调末级的非有限熔断、非规格化数清零、一阶超低频隔直与 0 dBFS 安全钳位。
// 【上游入口与下游输出】供 Mixer、RoomBus 与 Hoa16 末级调用，输入原始双精度/浮点样本并输出受限安全样本。
// 【线程模型与不变量】逐样本无锁、无堆分配、noexcept；遇 NaN/Inf 自动复位内部状态并输出 0，避免滤波器死锁。
// 【安全修改指南（供人类与轻量 AI 阅读）】保持极点 R=0.9993（48 kHz 下约 5.3 Hz，20 Hz 衰减 < 0.3 dB），变更后须跑故障注入与宿主机回归。

#pragma once

#include <algorithm>
#include <cmath>

namespace zenith::audio {

inline double flush_denormal(double value) noexcept {
    constexpr double threshold = 1e-24;
    if (!std::isfinite(value)) {
        return 0.0;
    }
    return std::abs(value) < threshold ? 0.0 : value;
}

inline float sanitize_clamp(double value) noexcept {
    if (!std::isfinite(value)) {
        return 0.0f;
    }
    return static_cast<float>(std::clamp(value, -1.0, 1.0));
}

struct DcBlocker {
    static constexpr double pole = 0.9993;
    double prev_in{};
    double prev_out{};

    void reset() noexcept {
        prev_in = 0.0;
        prev_out = 0.0;
    }

    double process(double x) noexcept {
        if (!std::isfinite(x)) {
            reset();
            return 0.0;
        }
        const double y = x - prev_in + pole * prev_out;
        if (!std::isfinite(y)) {
            reset();
            return 0.0;
        }
        prev_in = flush_denormal(x);
        prev_out = flush_denormal(y);
        return prev_out;
    }
};

}  // namespace zenith::audio
