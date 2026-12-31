// 【职责】实现双缓冲 O(1) 遥测见证器（Welford 方差、零抖动连发、轨迹熵与链式 HMAC-SHA256）。
// 【上下游】生产者热路径调用 record_*，消费者低频调用 seal_epoch，风控侧调用 verify_epoch。
// 【不变量】热路径零堆分配、无锁等待、单调戳防下溢；单原子字 seq_cst 状态机双缓冲交接（单封口消费者，引用计数支持多生产者扩展）。
// 【修改指南】验证须过 l170-macro-witness-test 与 pacing-witness；严禁在热路径拦截输入。
#include "l170_macro_witness.h"

#include <algorithm>
#include <array>
#include <atomic>
#include <bit>
#include <cmath>
#include <cstdint>
#include <cstring>
#include <new>

#include "l170_sha256.h"

namespace {

constexpr double kPi = 3.14159265358979323846;
constexpr double kMacroMinIpiUs = 5000.0;
constexpr double kMacroMaxIpiUs = 250000.0;
constexpr double kZeroJitterTolUs = 500.0;
constexpr uint32_t kMinIpiSamplesForVar = 12u;
constexpr double kLowIpiStdThresholdUs = 1200.0;
constexpr uint32_t kZeroJitterRunThreshold = 10u;
constexpr uint32_t kMinMotionSamples = 32u;
constexpr double kLowDirEntropyBits = 0.65;
constexpr double kLowStepEntropyBits = 0.55;
constexpr uint32_t kLinearRunThreshold = 24u;
constexpr size_t kCanonicalEpochBytes = 144u;
constexpr uint64_t kActiveBit = uint64_t{1} << 63;
constexpr uint64_t kSlot0Inc = uint64_t{1};
constexpr uint64_t kSlot1Inc = uint64_t{1} << 31;
constexpr uint64_t kSlotCountMask = (uint64_t{1} << 31) - 1u;
uint32_t state_active_idx(uint64_t s) noexcept { return static_cast<uint32_t>(s >> 63); }
uint64_t state_slot_inc(uint32_t idx) noexcept { return (idx == 0u) ? kSlot0Inc : kSlot1Inc; }
uint64_t state_slot_count(uint64_t s, uint32_t idx) noexcept {
    return (idx == 0u) ? (s & kSlotCountMask) : ((s >> 31) & kSlotCountMask);
}

struct WelfordStat {
    uint32_t n = 0;
    double mean = 0.0;
    double m2 = 0.0;

    void push(double x) noexcept {
        ++n;
        const double delta = x - mean;
        mean += delta / static_cast<double>(n);
        const double delta2 = x - mean;
        m2 += delta * delta2;
    }

    double std_dev() const noexcept {
        if (n < 2) {
            return 0.0;
        }
        const double var = m2 / static_cast<double>(n - 1);
        return (var > 0.0 && std::isfinite(var)) ? std::sqrt(var) : 0.0;
    }
};

struct SlotStats {
    WelfordStat ipi{};
    WelfordStat dwell{};
    uint64_t last_press_ns = 0;
    uint64_t last_event_ns = 0;
    double prev_ipi_us = 0.0;
    uint32_t zero_jitter_run = 0;
    uint32_t max_zero_jitter_run = 0;
    uint32_t macro_window_pairs = 0;
    uint32_t zero_jitter_pairs = 0;
    bool has_prev_ipi = false;
    bool is_down = false;
};

struct alignas(64) EpochBuffer {
    uint64_t window_start_ns = 0;
    uint64_t window_end_ns = 0;
    uint64_t last_motion_ns = 0;
    uint32_t action_samples = 0;
    uint32_t motion_samples = 0;
    uint32_t monotonic_anomaly_count = 0;
    uint32_t prev_dir_bin = 0;
    int32_t prev_step_px = 0;
    uint32_t linear_run = 0;
    uint32_t max_linear_run = 0;
    bool has_prev_motion = false;
    std::array<SlotStats, P18_WITNESS_SLOTS> slots{};
    std::array<uint32_t, 16> dir_hist{};
    std::array<uint32_t, 8> step_hist{};

    void reset() noexcept {
        window_start_ns = 0;
        window_end_ns = 0;
        last_motion_ns = 0;
        action_samples = 0;
        motion_samples = 0;
        monotonic_anomaly_count = 0;
        prev_dir_bin = 0;
        prev_step_px = 0;
        linear_run = 0;
        max_linear_run = 0;
        has_prev_motion = false;
        slots = {};
        dir_hist.fill(0);
        step_hist.fill(0);
    }
};

struct WitnessState {
    uint8_t nonce[16]{};
    uint8_t key[32]{};
    uint8_t prev_digest[32]{};
    uint64_t seq = 0;
    alignas(64) std::atomic<uint64_t> state{0};
    EpochBuffer buf[2]{};
};

struct ProducerGuard {
    WitnessState& w;
    uint32_t idx = 0;

    explicit ProducerGuard(WitnessState& state) noexcept : w(state) {
        uint64_t cur = w.state.load(std::memory_order_relaxed);
        for (;;) {
            const uint32_t slot = state_active_idx(cur);
            const uint64_t desired = cur + state_slot_inc(slot);
            if (w.state.compare_exchange_weak(cur, desired, std::memory_order_seq_cst,
                                              std::memory_order_relaxed)) {
                idx = slot;
                break;
            }
        }
    }

    ~ProducerGuard() noexcept {
        w.state.fetch_sub(state_slot_inc(idx), std::memory_order_seq_cst);
    }
    EpochBuffer& buffer() noexcept { return w.buf[idx]; }
};

void update_window_bounds(EpochBuffer& buf, uint64_t at_ns) noexcept {
    if (buf.window_start_ns == 0 || at_ns < buf.window_start_ns) {
        buf.window_start_ns = at_ns;
    }
    if (at_ns > buf.window_end_ns) {
        buf.window_end_ns = at_ns;
    }
}

void update_zero_jitter(SlotStats& slot, double dt_us) noexcept {
    const bool curr_in = (dt_us >= kMacroMinIpiUs && dt_us <= kMacroMaxIpiUs);
    const bool prev_in = (slot.prev_ipi_us >= kMacroMinIpiUs && slot.prev_ipi_us <= kMacroMaxIpiUs);
    if (slot.has_prev_ipi && curr_in && prev_in) {
        ++slot.macro_window_pairs;
        if (std::abs(dt_us - slot.prev_ipi_us) <= kZeroJitterTolUs) {
            ++slot.zero_jitter_run;
            ++slot.zero_jitter_pairs;
            slot.max_zero_jitter_run = std::max(slot.max_zero_jitter_run, slot.zero_jitter_run);
        } else {
            slot.zero_jitter_run = 0;
        }
    } else {
        slot.zero_jitter_run = 0;
    }
    slot.prev_ipi_us = dt_us;
    slot.has_prev_ipi = true;
}

template <size_t N>
double shannon_entropy(const std::array<uint32_t, N>& hist, uint32_t total) noexcept {
    if (total == 0) {
        return 0.0;
    }
    const double inv_total = 1.0 / static_cast<double>(total);
    double h = 0.0;
    for (uint32_t c : hist) {
        if (c > 0) {
            const double p = static_cast<double>(c) * inv_total;
            h -= p * std::log2(p);
        }
    }
    return (h > 0.0 && std::isfinite(h)) ? h : 0.0;
}

double sanitize_double(double v) noexcept {
    if (!std::isfinite(v) || v == 0.0) {
        return 0.0;
    }
    return v;
}

void write_le32(uint8_t* dst, uint32_t v) noexcept {
    dst[0] = static_cast<uint8_t>(v & 0xffu);
    dst[1] = static_cast<uint8_t>((v >> 8) & 0xffu);
    dst[2] = static_cast<uint8_t>((v >> 16) & 0xffu);
    dst[3] = static_cast<uint8_t>((v >> 24) & 0xffu);
}

void write_le64(uint8_t* dst, uint64_t v) noexcept {
    write_le32(dst, static_cast<uint32_t>(v & 0xffffffffu));
    write_le32(dst + 4, static_cast<uint32_t>(v >> 32));
}

void write_le_double(uint8_t* dst, double v) noexcept {
    const double clean = sanitize_double(v);
    uint64_t bits = 0;
    std::memcpy(&bits, &clean, sizeof(bits));
    write_le64(dst, bits);
}

void serialize_canonical(const P18WitnessEpoch& ep, uint8_t out[kCanonicalEpochBytes]) noexcept {
    size_t off = 0;
    std::memcpy(out + off, ep.prev_digest, 32);
    off += 32;
    std::memcpy(out + off, ep.nonce, 16);
    off += 16;
    write_le64(out + off, ep.seq);
    off += 8;
    write_le32(out + off, ep.version);
    off += 4;
    write_le32(out + off, ep.risk_flags);
    off += 4;
    write_le64(out + off, ep.window_start_ns);
    off += 8;
    write_le64(out + off, ep.window_end_ns);
    off += 8;
    write_le32(out + off, ep.action_samples);
    off += 4;
    write_le32(out + off, ep.motion_samples);
    off += 4;
    write_le32(out + off, ep.max_zero_jitter_run);
    off += 4;
    write_le32(out + off, ep.max_linear_run);
    off += 4;
    write_le32(out + off, ep.monotonic_anomaly_count);
    off += 4;
    write_le32(out + off, ep.reserved);
    off += 4;
    write_le_double(out + off, ep.min_ipi_std_us);
    off += 8;
    write_le_double(out + off, ep.min_dwell_std_us);
    off += 8;
    write_le_double(out + off, ep.periodic_stability_ratio);
    off += 8;
    write_le_double(out + off, ep.dir_entropy_bits);
    off += 8;
    write_le_double(out + off, ep.step_entropy_bits);
}

void summarize_slots(const EpochBuffer& buf, P18WitnessEpoch& ep) noexcept {
    bool has_ipi_std = false;
    bool has_dwell_std = false;
    uint32_t total_macro_pairs = 0;
    uint32_t total_zero_pairs = 0;
    for (const auto& s : buf.slots) {
        total_macro_pairs += s.macro_window_pairs;
        total_zero_pairs += s.zero_jitter_pairs;
        ep.max_zero_jitter_run = std::max(ep.max_zero_jitter_run, s.max_zero_jitter_run);
        if (s.ipi.n >= 2) {
            const double sd = s.ipi.std_dev();
            if (!has_ipi_std || sd < ep.min_ipi_std_us) {
                ep.min_ipi_std_us = sd;
                has_ipi_std = true;
            }
            if (s.ipi.n >= kMinIpiSamplesForVar && sd < kLowIpiStdThresholdUs) {
                ep.risk_flags |= P18_RISK_LOW_IPI_VARIANCE;
            }
        }
        if (s.dwell.n >= 2) {
            const double sd = s.dwell.std_dev();
            if (!has_dwell_std || sd < ep.min_dwell_std_us) {
                ep.min_dwell_std_us = sd;
                has_dwell_std = true;
            }
        }
    }
    if (ep.max_zero_jitter_run >= kZeroJitterRunThreshold) {
        ep.risk_flags |= P18_RISK_ZERO_JITTER_RUN;
    }
    if (total_macro_pairs > 0) {
        ep.periodic_stability_ratio =
            static_cast<double>(total_zero_pairs) / static_cast<double>(total_macro_pairs);
    }
}

void summarize_motion(const EpochBuffer& buf, P18WitnessEpoch& ep) noexcept {
    ep.motion_samples = buf.motion_samples;
    ep.max_linear_run = buf.max_linear_run;
    ep.dir_entropy_bits = shannon_entropy(buf.dir_hist, buf.motion_samples);
    ep.step_entropy_bits = shannon_entropy(buf.step_hist, buf.motion_samples);
    if (buf.motion_samples < kMinMotionSamples) {
        return;
    }
    const bool low_entropy =
        (ep.dir_entropy_bits < kLowDirEntropyBits && ep.step_entropy_bits < kLowStepEntropyBits);
    if (low_entropy || ep.max_linear_run >= kLinearRunThreshold) {
        ep.risk_flags |= P18_RISK_LINEAR_MOUSE_TRAJ;
    }
}

}  // namespace

extern "C" void* p18_witness_create(const uint8_t nonce[16], const uint8_t key[32]) {
    if (!nonce || !key) {
        return nullptr;
    }
    auto* state = new (std::nothrow) WitnessState();
    if (!state) {
        return nullptr;
    }
    std::memcpy(state->nonce, nonce, 16);
    std::memcpy(state->key, key, 32);
    return state;
}

extern "C" void p18_witness_destroy(void* witness) {
    delete static_cast<WitnessState*>(witness);
}

extern "C" void p18_witness_record_action(void* witness, uint32_t action_slot, uint8_t is_press,
                                          uint64_t at_ns) {
    if (!witness || action_slot >= P18_WITNESS_SLOTS) {
        return;
    }
    ProducerGuard guard(*static_cast<WitnessState*>(witness));
    EpochBuffer& buf = guard.buffer();
    SlotStats& slot = buf.slots[action_slot];
    if (at_ns == 0 || (slot.last_event_ns != 0 && at_ns <= slot.last_event_ns)) {
        ++buf.monotonic_anomaly_count;
        return;
    }
    update_window_bounds(buf, at_ns);
    ++buf.action_samples;
    if (is_press != 0) {
        if (slot.last_press_ns != 0 && at_ns > slot.last_press_ns) {
            const double dt_us = static_cast<double>(at_ns - slot.last_press_ns) / 1000.0;
            slot.ipi.push(dt_us);
            update_zero_jitter(slot, dt_us);
        }
        slot.last_press_ns = at_ns;
        slot.is_down = true;
    } else {
        if (slot.is_down && slot.last_press_ns != 0 && at_ns > slot.last_press_ns) {
            const double dwell_us = static_cast<double>(at_ns - slot.last_press_ns) / 1000.0;
            slot.dwell.push(dwell_us);
        }
        slot.is_down = false;
    }
    slot.last_event_ns = at_ns;
}

extern "C" void p18_witness_record_mouse_delta(void* witness, int32_t dx, int32_t dy,
                                               uint64_t at_ns) {
    if (!witness || (dx == 0 && dy == 0)) {
        return;
    }
    ProducerGuard guard(*static_cast<WitnessState*>(witness));
    EpochBuffer& buf = guard.buffer();
    if (at_ns == 0 || (buf.last_motion_ns != 0 && at_ns <= buf.last_motion_ns)) {
        ++buf.monotonic_anomaly_count;
        return;
    }
    update_window_bounds(buf, at_ns);
    buf.last_motion_ns = at_ns;
    double angle = std::atan2(static_cast<double>(dy), static_cast<double>(dx));
    if (angle < 0.0) {
        angle += 2.0 * kPi;
    }
    const uint32_t dir_bin = static_cast<uint32_t>(angle * (16.0 / (2.0 * kPi))) & 15u;
    const double mag = std::sqrt(static_cast<double>(dx) * static_cast<double>(dx) +
                                 static_cast<double>(dy) * static_cast<double>(dy));
    const int32_t mag_px = static_cast<int32_t>(std::lround(mag));
    uint32_t step_bin = 0;
    if (mag_px > 1) {
        step_bin = std::min<uint32_t>(
            7u, static_cast<uint32_t>(std::bit_width(static_cast<uint32_t>(mag_px)) - 1u));
    }
    ++buf.dir_hist[dir_bin];
    ++buf.step_hist[step_bin];
    if (buf.has_prev_motion && dir_bin == buf.prev_dir_bin &&
        std::abs(mag_px - buf.prev_step_px) <= 1) {
        ++buf.linear_run;
        buf.max_linear_run = std::max(buf.max_linear_run, buf.linear_run);
    } else {
        buf.linear_run = 0;
    }
    buf.prev_dir_bin = dir_bin;
    buf.prev_step_px = mag_px;
    buf.has_prev_motion = true;
    ++buf.motion_samples;
}

extern "C" int p18_witness_seal_epoch(void* witness, P18WitnessEpoch* out_epoch) {
    if (!witness || !out_epoch) {
        return 0;
    }
    auto& w = *static_cast<WitnessState*>(witness);
    uint64_t cur = w.state.fetch_xor(kActiveBit, std::memory_order_seq_cst);
    const uint32_t frozen_idx = state_active_idx(cur);
    while (state_slot_count(cur, frozen_idx) != 0u) {
        cur = w.state.load(std::memory_order_seq_cst);
    }

    EpochBuffer& frozen = w.buf[frozen_idx];
    P18WitnessEpoch ep{};
    ep.version = P18_WITNESS_VERSION;
    ep.seq = ++w.seq;
    std::memcpy(ep.nonce, w.nonce, 16);
    ep.window_start_ns = frozen.window_start_ns;
    ep.window_end_ns = frozen.window_end_ns;
    ep.action_samples = frozen.action_samples;
    ep.monotonic_anomaly_count = frozen.monotonic_anomaly_count;
    summarize_slots(frozen, ep);
    summarize_motion(frozen, ep);
    ep.min_ipi_std_us = sanitize_double(ep.min_ipi_std_us);
    ep.min_dwell_std_us = sanitize_double(ep.min_dwell_std_us);
    ep.periodic_stability_ratio = sanitize_double(ep.periodic_stability_ratio);
    ep.dir_entropy_bits = sanitize_double(ep.dir_entropy_bits);
    ep.step_entropy_bits = sanitize_double(ep.step_entropy_bits);
    std::memcpy(ep.prev_digest, w.prev_digest, 32);

    uint8_t canonical[kCanonicalEpochBytes]{};
    serialize_canonical(ep, canonical);
    p18::l170::hmac_sha256(w.key, 32, canonical, kCanonicalEpochBytes, ep.digest);
    std::memcpy(w.prev_digest, ep.digest, 32);
    frozen.reset();
    *out_epoch = ep;
    return 1;
}

extern "C" int p18_witness_verify_epoch(const P18WitnessEpoch* epoch, const uint8_t prev_digest[32],
                                        const uint8_t key[32]) {
    if (!epoch || !prev_digest || !key) {
        return 0;
    }
    if (epoch->version != P18_WITNESS_VERSION || epoch->seq == 0) {
        return 0;
    }
    if (!p18::l170::ct_equal_32(epoch->prev_digest, prev_digest)) {
        return 0;
    }
    uint8_t canonical[kCanonicalEpochBytes]{};
    serialize_canonical(*epoch, canonical);
    uint8_t expected[32]{};
    p18::l170::hmac_sha256(key, 32, canonical, kCanonicalEpochBytes, expected);
    return p18::l170::ct_equal_32(expected, epoch->digest) ? 1 : 0;
}
