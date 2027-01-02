// 【模块职责】向自有立体声渲染器和 P11 扩展的标准回调接口提供固定开销的空间混音。
// 【上游入口与下游输出】控制线程发布已编译的方向、撞击或节拍事件，音频线程消费并写出 float32 PCM。
// 【线程模型与不变量】48 kHz 单生产者单消费者，注册/解绑/复位只允许宿主完全停流后执行。无报错文本、文件或锁。
// 【安全修改指南（供人类与轻量 AI 阅读）】默认旁通；只有独立单声道素材才可选空间流，不能把整首音乐当独立声源。先跑离线脉冲和静音负例。

#pragma once

#include <algorithm>
#include <atomic>
#include <cmath>
#include <cstdint>
#include <memory>
#include "l167_rt_guards.hpp"
#include "music.hpp"
#include "modal.hpp"

namespace zenith::audio {

enum class Mode : unsigned { pass, source, impact, music, impact_pair };
enum class Kind : unsigned { scene, strike, beat, strike_at };

struct Control {
    Kind type{};
    Spatial spatial{};
    Strike hit{};
    unsigned lane{};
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
    if (!std::isfinite(sample)) {
        return 0.0f;
    }
    // BS.1770-4 附件二四相插值：最大行绝对值和 16571/8192；上界 0.43 留出相间峰值余量。
    const double amplitude = std::abs(sample);
    if (amplitude <= 0.30) {
        return std::clamp(static_cast<float>(sample), -1.0f, 1.0f);
    }
    const double excess = amplitude - 0.30;
    const double eased = 0.30 + (0.13 * excess) / (0.13 + excess);
    const float shaped = static_cast<float>(std::copysign(eased, sample));
    return std::isfinite(shaped) ? std::clamp(shaped, -1.0f, 1.0f) : 0.0f;
}

inline constexpr unsigned voice_slots = 8;

struct PairSpace {
    std::array<Binaural, 2> ears{};
    std::array<unsigned, voice_slots> seat{};
};

struct EchoSpace {
    std::array<Binaural, 2> ears{};
    std::array<std::array<Voice, voice_slots>, 2> voices{};

    void trigger(const Control& input) noexcept {
        if (input.lane < 2 || input.lane - 2 >= 2) {
            return;
        }
        const unsigned index = input.lane - 2;
        for (auto& voice : voices[index]) {
            if (!voice.active()) {
                ears[index].set(input.spatial);
                voice.trigger(input.hit);
                return;
            }
        }
    }

    Stereo next(unsigned index) noexcept {
        double sum = 0.;
        for (auto& voice : voices[index]) {
            sum += voice.next();
        }
        return ears[index].push(sum);
    }
};

class Mixer {
    static_assert(std::atomic<unsigned>::is_always_lock_free);
    static_assert(std::atomic<double>::is_always_lock_free);
    static constexpr unsigned slots = voice_slots;
    static constexpr unsigned fade_samples = 96;
    Mode mode;
    Binaural ears;
    std::unique_ptr<PairSpace> seat_space;
    std::unique_ptr<EchoSpace> echoes;
    Music music;
    std::array<Voice, slots> voices{};
    std::array<DcBlocker, 2> dc_block{};
    unsigned active{};
    unsigned rejected_count{};
    unsigned invalid_count{};
    std::atomic<unsigned> rejected{0};
    std::atomic<unsigned> invalid{0};
    std::atomic<unsigned> published_active{0};
    std::atomic<double> published_bpm{120.0};
    std::atomic<double> published_amount{0.0};

    void publish_stats() noexcept {
        published_bpm.store(music.bpm(), std::memory_order_relaxed);
        published_amount.store(music.current(), std::memory_order_relaxed);
        rejected.store(rejected_count, std::memory_order_relaxed);
        invalid.store(invalid_count, std::memory_order_relaxed);
        published_active.store(active, std::memory_order_relaxed);
    }

    float last_left_{0.0f};
    float last_right_{0.0f};
    unsigned fade_in_remaining_{0};
    bool has_rendered_{false};
    unsigned fade_out_remaining_{0};
    float fade_out_start_left_{0.0f};
    float fade_out_start_right_{0.0f};
    float fade_from_left_{0.0f};
    float fade_from_right_{0.0f};

    void fade_out(float* out, unsigned frames) noexcept {
        if (fade_out_remaining_ == 0 && std::abs(last_left_) + std::abs(last_right_) > 1e-6f) {
            fade_out_start_left_ = last_left_;
            fade_out_start_right_ = last_right_;
            fade_out_remaining_ = fade_samples;
        }
        const unsigned count = std::min(frames, fade_out_remaining_);
        const float denom = static_cast<float>(fade_samples);
        for (unsigned pos = 0; pos < count; ++pos) {
            --fade_out_remaining_;
            const float scale = static_cast<float>(fade_out_remaining_) / denom;
            const float left = fade_out_start_left_ * scale;
            const float right = fade_out_start_right_ * scale;
            out[pos * 2] = left;
            out[pos * 2 + 1] = right;
            last_left_ = left;
            last_right_ = right;
        }
        if (count < frames) {
            std::fill_n(out + count * 2, (frames - count) * 2, 0.0f);
            last_left_ = 0.0f;
            last_right_ = 0.0f;
        }
    }

    void handle_underrun(float* out, unsigned frames, int target) noexcept {
        if (target == 2) {
            fade_out(out, frames);
        } else {
            std::fill_n(out, frames * static_cast<unsigned>(target), 0.0f);
            fade_out_remaining_ = 0;
            last_left_ = 0.0f;
            last_right_ = 0.0f;
        }
        if (has_rendered_) {
            fade_from_left_ = last_left_;
            fade_from_right_ = last_right_;
            fade_in_remaining_ = fade_samples;
        }
        ++invalid_count;
        invalid.store(invalid_count, std::memory_order_relaxed);
    }

    double pulse() noexcept {
        double amount = 0;
        for (unsigned index = 0; index < active; ++index) {
            amount += voices[index].next();
        }
        return amount;
    }

    Stereo pair() noexcept {
        std::array<double, 2> amounts{};
        for (unsigned index = 0; index < active; ++index) {
            amounts[seat_space->seat[index]] += voices[index].next();
        }
        const auto left = seat_space->ears[0].push(amounts[0]);
        const auto right = seat_space->ears[1].push(amounts[1]);
        Stereo mixed{left.left + right.left, left.right + right.right};
        if (echoes) {
            for (unsigned index = 0; index < 2; ++index) {
                const auto echo = echoes->next(index);
                mixed.left += echo.left;
                mixed.right += echo.right;
            }
        }
        return mixed;
    }

    void compact() noexcept {
        unsigned count = 0;
        for (unsigned index = 0; index < active; ++index) {
            if (voices[index].active()) {
                if (index != count) {
                    voices[count] = voices[index];
                    if (seat_space) {
                        seat_space->seat[count] = seat_space->seat[index];
                    }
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
        if (item.type == Kind::strike_at && item.lane >= 2) {
            if (echoes && item.lane - 2 < 2) {
                echoes->trigger(item);
            }
            return;
        }
        if (item.type == Kind::strike_at && (!seat_space || item.lane >= 2)) {
            return;
        }
        if (active >= slots) {
            ++rejected_count;
            return;
        }
        if (item.type == Kind::strike_at) {
            seat_space->ears[item.lane].set(item.spatial);
            seat_space->seat[active] = item.lane;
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
        const auto effects = seat_space ? pair() : ears.push(pulse());
        return {track.left + effects.left, track.right + effects.right};
    }

public:
    Head head;
    Queue events;

    explicit Mixer(Mode selected, std::unique_ptr<PairSpace> spatial_pair = nullptr,
                   std::unique_ptr<EchoSpace> reflection_space = nullptr) noexcept
        : mode(selected), seat_space(std::move(spatial_pair)), echoes(std::move(reflection_space)) {
        Spatial center{};
        head.configure(center, {1.0, 0.0, 0.0}, 1.0, 0.0);
        ears.set(center);
        if (seat_space) {
            for (auto& lane : seat_space->ears) {
                lane.set(center);
            }
        }
        if (echoes) {
            for (auto& lane : echoes->ears) {
                lane.set(center);
            }
        }
        publish_stats();
    }

    bool reflection_ready() const noexcept { return echoes != nullptr; }

    double read(unsigned index) const noexcept {
        switch (index) {
            case 0:
                return published_bpm.load(std::memory_order_relaxed);
            case 1:
                return published_amount.load(std::memory_order_relaxed);
            case 2:
                return double(rejected.load(std::memory_order_relaxed));
            case 3:
                return double(invalid.load(std::memory_order_relaxed));
            case 4:
                return double(published_active.load(std::memory_order_relaxed));
            default:
                return -1.0;
        }
    }

    void process(const float* input, float* out, unsigned frames, int channels, int target) noexcept {
        const ScopedDenormalGuard denormal_guard{};
        if (!out || !frames || frames > 65536 || target < 1 || target > 8) {
            return;
        }
        bool legal = (channels == 2 && mode != Mode::source) || (channels == 1 && mode == Mode::source);
        if (!input || !legal || target != 2 || (channels == 1 && input == out)) {
            handle_underrun(out, frames, target);
            return;
        }
        fade_out_remaining_ = 0;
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
                ++invalid_count;
            }
            float out_left = static_cast<float>(std::clamp(left, -1.0, 1.0));
            float out_right = static_cast<float>(std::clamp(right, -1.0, 1.0));
            if (mode != Mode::pass) {
                Stereo result = render(left, right);
                out_left = limit(dc_block[0].process(result.left));
                out_right = limit(dc_block[1].process(result.right));
            }
            if (fade_in_remaining_ > 0) {
                const float gain = static_cast<float>(fade_samples - fade_in_remaining_ + 1) /
                                   static_cast<float>(fade_samples);
                out_left = fade_from_left_ * (1.0f - gain) + out_left * gain;
                out_right = fade_from_right_ * (1.0f - gain) + out_right * gain;
                --fade_in_remaining_;
            }
            out[pos * 2] = out_left;
            out[pos * 2 + 1] = out_right;
            last_left_ = out_left;
            last_right_ = out_right;
        }
        has_rendered_ = true;
        compact();
        publish_stats();
    }
};

}
