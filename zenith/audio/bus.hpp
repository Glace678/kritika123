// 【模块职责】向自有立体声渲染器和 P11 扩展的标准回调接口提供固定开销的空间混音。
// 【上游入口与下游输出】控制线程发布已编译的方向、撞击或节拍事件，音频线程消费并写出 float32 PCM。
// 【线程模型与不变量】48 kHz 单生产者单消费者，注册/解绑/复位只允许宿主完全停流后执行。无报错文本、文件或锁。
// 【安全修改指南（供人类与轻量 AI 阅读）】默认旁通；只有独立单声道素材才可选空间流，不能把整首音乐当独立声源。先跑离线脉冲和静音负例。

#pragma once

#include <atomic>
#include <cstdint>
#include "music.hpp"
#include "modal.hpp"

namespace zenith::audio {

enum class Mode : unsigned { pass, source, impact, music };
enum class Kind : unsigned { scene, strike, beat };

struct Control {
    Kind type{};
    Spatial spatial{};
    Strike hit{};
};

class Queue {
    static_assert(std::atomic<unsigned>::is_always_lock_free);
    static constexpr unsigned capacity = 64;
    std::array<Control, capacity> data{};
    alignas(64) std::atomic<unsigned> pushed{};
    alignas(64) std::atomic<unsigned> consumed{};

public:
    bool push(const Control& command) noexcept {
        const auto index = pushed.load(std::memory_order_relaxed);
        if (index - consumed.load(std::memory_order_acquire) == capacity) {
            return false;
        }
        data[index % capacity] = command;
        pushed.store(index + 1, std::memory_order_release);
        return true;
    }

    bool pop(Control& command) noexcept {
        const auto index = consumed.load(std::memory_order_relaxed);
        if (index == pushed.load(std::memory_order_acquire)) {
            return false;
        }
        command = data[index % capacity];
        consumed.store(index + 1, std::memory_order_release);
        return true;
    }
};

inline float limit(double sample) noexcept {
    // BS.1770-4 附件二四相插值：最大行绝对值和 16571/8192；上界 0.43 留出相间峰值余量。
    const double amplitude = std::abs(sample);
    if (amplitude <= 0.30) {
        return static_cast<float>(sample);
    }
    const double excess = amplitude - 0.30;
    const double eased = 0.30 + (0.13 * excess) / (0.13 + excess);
    return static_cast<float>(std::copysign(eased, sample));
}

class Mixer {
    static constexpr unsigned slots = 8;
    Mode mode;
    Binaural ears;
    Music music;
    std::array<Voice, slots> voices{};
    unsigned active{};
    unsigned rejected{};
    unsigned invalid{};

    double pulse() noexcept {
        double amount = 0;
        for (unsigned index = 0; index < active; ++index) {
            amount += voices[index].next();
        }
        return amount;
    }

    void compact() noexcept {
        unsigned count = 0;
        for (unsigned index = 0; index < active; ++index) {
            if (voices[index].active()) {
                if (index != count) {
                    voices[count] = voices[index];
                }
                ++count;
            }
        }
        active = count;
    }

    void apply(const Control& item) noexcept {
        if (item.type == Kind::scene) {
            ears.set(item.spatial);
            return;
        }
        if (item.type == Kind::beat) {
            music.accent();
            return;
        }
        if (active >= slots) {
            ++rejected;
            return;
        }
        voices[active++].trigger(item.hit);
        if (item.hit.accent) {
            music.accent();
        }
    }

    Stereo render(double left, double right) noexcept {
        if (mode == Mode::source) {
            return ears.push(left);
        }
        const auto track = music.push({left, right});
        if (mode == Mode::music) {
            return track;
        }
        const auto effects = ears.push(pulse());
        return {track.left + effects.left, track.right + effects.right};
    }

public:
    Head head;
    Queue events;

    explicit Mixer(Mode selected) noexcept : mode(selected) {
        Spatial center{};
        head.configure(center, {1.0, 0.0, 0.0}, 1.0, 0.0);
        ears.set(center);
    }

    double read(unsigned index) const noexcept {
        const double fields[]{music.bpm(), music.current(), double(rejected), double(invalid), double(active)};
        if (index >= std::size(fields)) {
            return -1.0;
        }
        return fields[index];
    }

    void process(const float* input, float* out, unsigned frames, int channels, int target) noexcept {
        if (!out || !frames || frames > 65536 || target < 1 || target > 8) {
            return;
        }
        bool legal = (channels == 2 && mode != Mode::source) || (channels == 1 && mode == Mode::source);
        if (!input || !legal || target != 2 || (channels == 1 && input == out)) {
            std::fill_n(out, frames * static_cast<unsigned>(target), 0.0f);
            ++invalid;
            return;
        }
        Control message{};
        for (int index = 0; index < 64 && events.pop(message); ++index) {
            apply(message);
        }
        for (unsigned pos = 0; pos < frames; ++pos) {
            double left = input[pos * channels];
            double right = input[pos * channels + (channels - 1)];
            if (!std::isfinite(left) || !std::isfinite(right)) {
                left = 0;
                right = 0;
                ++invalid;
            }
            if (mode == Mode::pass) {
                out[pos * 2] = static_cast<float>(left);
                out[pos * 2 + 1] = static_cast<float>(right);
                continue;
            }
            Stereo result = render(left, right);
            out[pos * 2] = limit(result.left);
            out[pos * 2 + 1] = limit(result.right);
        }
        compact();
    }
};

}
