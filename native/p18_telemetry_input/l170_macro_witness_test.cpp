// 【职责】独立 C++20 验证套件，核验 SHA-256/HMAC 向量、链式防篡改、检出率/误报率与零堆分配。
// 【上下游】直接链接 telemetry.cpp、foreground_mouse.cpp 与 l170_macro_witness.cpp 输出 JSON 报告。
// 【不变量】全确定性随机种子、可复现样本集、热路径全局 operator new 计数严格为 0。
// 【修改指南】禁止放宽检出率 >= 99%、误报率 = 0% 或单次耗时 < 500 ns 验收门限。
#include <atomic>
#include <chrono>
#include <cmath>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <new>
#include <random>
#include <thread>
#include <vector>

#include "l170_sha256.h"
#include "telemetry.h"

namespace {

std::atomic<bool> g_track_allocs{false};
std::atomic<uint64_t> g_alloc_count{0};

}  // namespace

void* operator new(std::size_t n) {
    if (g_track_allocs.load(std::memory_order_relaxed)) {
        g_alloc_count.fetch_add(1, std::memory_order_relaxed);
    }
    void* p = std::malloc(n ? n : 1);
    if (!p) {
        throw std::bad_alloc();
    }
    return p;
}

void* operator new[](std::size_t n) { return ::operator new(n); }
void operator delete(void* p) noexcept { std::free(p); }
void operator delete[](void* p) noexcept { std::free(p); }
void operator delete(void* p, std::size_t) noexcept { std::free(p); }
void operator delete[](void* p, std::size_t) noexcept { std::free(p); }

namespace {

constexpr uint8_t kTestNonce[16] = {0x10, 0x21, 0x32, 0x43, 0x54, 0x65, 0x76, 0x87,
                                    0x98, 0xa9, 0xba, 0xcb, 0xdc, 0xed, 0xfe, 0x0f};
constexpr uint8_t kTestKey[32] = {0x00, 0x01, 0x02, 0x03, 0x04, 0x05, 0x06, 0x07,
                                  0x08, 0x09, 0x0a, 0x0b, 0x0c, 0x0d, 0x0e, 0x0f,
                                  0x10, 0x11, 0x12, 0x13, 0x14, 0x15, 0x16, 0x17,
                                  0x18, 0x19, 0x1a, 0x1b, 0x1c, 0x1d, 0x1e, 0x1f};

bool hex_eq(const uint8_t digest[32], const char* hex) {
    for (size_t i = 0; i < 32; ++i) {
        unsigned hi = 0, lo = 0;
        auto parse = [](char c) -> unsigned {
            if (c >= '0' && c <= '9') return static_cast<unsigned>(c - '0');
            if (c >= 'a' && c <= 'f') return static_cast<unsigned>(c - 'a' + 10);
            return static_cast<unsigned>(c - 'A' + 10);
        };
        hi = parse(hex[i * 2]);
        lo = parse(hex[i * 2 + 1]);
        if (digest[i] != static_cast<uint8_t>((hi << 4) | lo)) {
            return false;
        }
    }
    return true;
}

bool test_sha256_vectors() {
    uint8_t out[32]{};
    p18::l170::sha256(reinterpret_cast<const uint8_t*>(""), 0, out);
    if (!hex_eq(out, "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855")) {
        return false;
    }
    p18::l170::sha256(reinterpret_cast<const uint8_t*>("abc"), 3, out);
    if (!hex_eq(out, "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad")) {
        return false;
    }
    const char* two_blk = "abcdbcdecdefdefgefghfghighijhijkijkljklmklmnlmnomnopnopq";
    p18::l170::sha256(reinterpret_cast<const uint8_t*>(two_blk), std::strlen(two_blk), out);
    return hex_eq(out, "248d6a61d20638b8e5c026930c3e6039a33ce45964ff2167f6ecedd419db06c1");
}

bool test_rfc4231_hmac_vectors() {
    uint8_t out[32]{};
    uint8_t k1[20];
    std::memset(k1, 0x0b, sizeof(k1));
    const char* d1 = "Hi There";
    p18::l170::hmac_sha256(k1, sizeof(k1), reinterpret_cast<const uint8_t*>(d1), 8, out);
    if (!hex_eq(out, "b0344c61d8db38535ca8afceaf0bf12b881dc200c9833da726e9376c2e32cff7")) {
        return false;
    }
    const char* k2 = "Jefe";
    const char* d2 = "what do ya want for nothing?";
    p18::l170::hmac_sha256(reinterpret_cast<const uint8_t*>(k2), 4,
                           reinterpret_cast<const uint8_t*>(d2), std::strlen(d2), out);
    if (!hex_eq(out, "5bdcc146bf60754e6a042426089575c75a003f089d2739839dec58b964ec3843")) {
        return false;
    }
    uint8_t k3[20], d3[50];
    std::memset(k3, 0xaa, sizeof(k3));
    std::memset(d3, 0xdd, sizeof(d3));
    p18::l170::hmac_sha256(k3, sizeof(k3), d3, sizeof(d3), out);
    if (!hex_eq(out, "773ea91e36800e46854db8ebd09181a72959098b3ef8c122d9635514ced565fe")) {
        return false;
    }
    uint8_t k6[131];
    std::memset(k6, 0xaa, sizeof(k6));
    const char* d6 = "Test Using Larger Than Block-Size Key - Hash Key First";
    p18::l170::hmac_sha256(k6, sizeof(k6), reinterpret_cast<const uint8_t*>(d6), std::strlen(d6),
                           out);
    if (!hex_eq(out, "60e431591ee0b67f0d8a26aacbf5b77f8e0bc6213728c5140546040f0ee37f54")) {
        return false;
    }
    const char* d7 =
        "This is a test using a larger than block-size key and a larger than block-size data. "
        "The key needs to be hashed before being used by the HMAC algorithm.";
    p18::l170::hmac_sha256(k6, sizeof(k6), reinterpret_cast<const uint8_t*>(d7), std::strlen(d7),
                           out);
    return hex_eq(out, "9b09ffa71b942fcb27635fbcd5b0e944bfdc63644f0713938a7f51535c3a35e2");
}

bool check_tamper_rejected(const P18WitnessEpoch& ep, const uint8_t prev[32]) {
    auto flip_fail = [&](auto mutate) {
        P18WitnessEpoch mod = ep;
        mutate(mod);
        return p18_witness_verify_epoch(&mod, prev, kTestKey) == 0;
    };
    const bool rejected =
        flip_fail([](auto& m) { m.version ^= 1u; }) &&
        flip_fail([](auto& m) { m.risk_flags ^= 1u; }) &&
        flip_fail([](auto& m) { m.seq ^= 1u; }) &&
        flip_fail([](auto& m) { m.nonce[3] ^= 0x80u; }) &&
        flip_fail([](auto& m) { m.action_samples ^= 1u; }) &&
        flip_fail([](auto& m) { m.dir_entropy_bits += 0.001; }) &&
        flip_fail([](auto& m) { m.prev_digest[0] ^= 1u; }) &&
        flip_fail([](auto& m) { m.digest[31] ^= 1u; });
    if (!rejected) return false;
    uint8_t wrong_key[32]{};
    std::memcpy(wrong_key, kTestKey, 32);
    wrong_key[0] ^= 1u;
    return p18_witness_verify_epoch(&ep, prev, wrong_key) == 0;
}

bool test_hmac_chain_and_tamper() {
    void* w = p18_witness_create(kTestNonce, kTestKey);
    if (!w) return false;
    std::vector<P18WitnessEpoch> chain;
    uint64_t ts = 1'000'000'000ull;
    for (int i = 0; i < 12; ++i) {
        p18_witness_record_action(w, static_cast<uint32_t>(i % 8), 1, ts);
        ts += 20'000'000ull;
        p18_witness_record_action(w, static_cast<uint32_t>(i % 8), 0, ts);
        ts += 20'000'000ull;
        p18_witness_record_mouse_delta(w, 3 + i, -2, ts);
        ts += 5'000'000ull;
        P18WitnessEpoch ep{};
        if (!p18_witness_seal_epoch(w, &ep)) {
            p18_witness_destroy(w);
            return false;
        }
        chain.push_back(ep);
    }
    p18_witness_destroy(w);

    uint8_t expected_prev[32]{};
    for (size_t i = 0; i < chain.size(); ++i) {
        if (chain[i].seq != i + 1) return false;
        if (!p18_witness_verify_epoch(&chain[i], expected_prev, kTestKey)) return false;
        if (!check_tamper_rejected(chain[i], expected_prev)) return false;
        std::memcpy(expected_prev, chain[i].digest, 32);
    }
    // Skipped epoch (chain[5] verified against chain[3]'s digest) and replay must fail.
    if (p18_witness_verify_epoch(&chain[5], chain[3].digest, kTestKey) != 0) return false;
    if (p18_witness_verify_epoch(&chain[2], chain[7].digest, kTestKey) != 0) return false;
    return true;
}

bool run_macro_key_sample(std::mt19937_64& rng, double period_ms, uint32_t slot) {
    void* w = p18_witness_create(kTestNonce, kTestKey);
    std::uniform_real_distribution<double> usb_jitter_us(0.0, 300.0);
    std::uniform_real_distribution<double> dwell_us(4000.0, 4500.0);
    uint64_t ts = 10'000'000'000ull;
    for (int i = 0; i < 20; ++i) {
        p18_witness_record_action(w, slot, 1, ts);
        const uint64_t hold_ns = static_cast<uint64_t>(dwell_us(rng) * 1000.0);
        p18_witness_record_action(w, slot, 0, ts + hold_ns);
        const double step_us = period_ms * 1000.0 + usb_jitter_us(rng);
        ts += static_cast<uint64_t>(step_us * 1000.0);
    }
    P18WitnessEpoch ep{};
    p18_witness_seal_epoch(w, &ep);
    p18_witness_destroy(w);
    return ep.risk_flags != P18_RISK_NONE;
}

bool run_macro_mouse_sample(std::mt19937_64& rng) {
    void* w = p18_witness_create(kTestNonce, kTestKey);
    std::uniform_real_distribution<double> angle_dist(0.0, 6.283185307179586);
    std::uniform_real_distribution<double> step_dist(3.0, 18.0);
    const double ang = angle_dist(rng);
    const double step = step_dist(rng);
    const int32_t dx = static_cast<int32_t>(std::lround(std::cos(ang) * step));
    const int32_t dy = static_cast<int32_t>(std::lround(std::sin(ang) * step));
    const int32_t safe_dx = (dx == 0 && dy == 0) ? 4 : dx;
    uint64_t ts = 20'000'000'000ull;
    for (int i = 0; i < 48; ++i) {
        p18_witness_record_mouse_delta(w, safe_dx, dy, ts);
        ts += 1'000'000ull;
    }
    P18WitnessEpoch ep{};
    p18_witness_seal_epoch(w, &ep);
    p18_witness_destroy(w);
    return (ep.risk_flags & P18_RISK_LINEAR_MOUSE_TRAJ) != 0;
}

bool run_human_combo_sample(std::mt19937_64& rng) {
    void* w = p18_witness_create(kTestNonce, kTestKey);
    std::uniform_real_distribution<double> cps_dist(8.0, 15.0);
    std::uniform_real_distribution<double> sigma_dist(8.0, 25.0);
    const double base_ms = 1000.0 / cps_dist(rng);
    const double sigma_ms = sigma_dist(rng);
    std::normal_distribution<double> jitter_ms(0.0, sigma_ms);
    std::uniform_real_distribution<double> dwell_ms(22.0, 65.0);
    uint64_t ts = 30'000'000'000ull;
    for (int i = 0; i < 24; ++i) {
        const double burst_shift = (i % 6 == 0) ? 18.0 : 0.0;
        const double ipi_ms = std::max(32.0, base_ms + burst_shift + jitter_ms(rng));
        const double hold_ms = std::min(ipi_ms * 0.6, dwell_ms(rng));
        p18_witness_record_action(w, 0, 1, ts);
        p18_witness_record_action(w, 0, 0, ts + static_cast<uint64_t>(hold_ms * 1e6));
        ts += static_cast<uint64_t>(ipi_ms * 1e6);
    }
    P18WitnessEpoch ep{};
    p18_witness_seal_epoch(w, &ep);
    p18_witness_destroy(w);
    return ep.risk_flags != P18_RISK_NONE;
}

bool run_human_mouse_sample(std::mt19937_64& rng) {
    void* w = p18_witness_create(kTestNonce, kTestKey);
    std::uniform_real_distribution<double> start_ang(0.0, 6.283185307179586);
    std::uniform_real_distribution<double> arc_dist(0.8, 2.2);
    std::uniform_real_distribution<double> peak_speed(12.0, 42.0);
    std::normal_distribution<double> tremor(0.0, 1.8);
    const double a0 = start_ang(rng);
    const double arc = (rng() & 1u) ? arc_dist(rng) : -arc_dist(rng);
    const double vmax = peak_speed(rng);
    uint64_t ts = 40'000'000'000ull;
    for (int i = 0; i < 60; ++i) {
        const double u = static_cast<double>(i) / 59.0;
        const double speed = std::max(1.0, vmax * std::sin(3.14159265358979323846 * u));
        const double ang = a0 + arc * u;
        const int32_t dx = static_cast<int32_t>(std::lround(std::cos(ang) * speed + tremor(rng)));
        const int32_t dy = static_cast<int32_t>(std::lround(std::sin(ang) * speed + tremor(rng)));
        if (dx != 0 || dy != 0) {
            p18_witness_record_mouse_delta(w, dx, dy, ts);
        }
        ts += 1'000'000ull;
    }
    P18WitnessEpoch ep{};
    p18_witness_seal_epoch(w, &ep);
    p18_witness_destroy(w);
    return ep.risk_flags != P18_RISK_NONE;
}

bool test_monotonic_regression() {
    void* w = p18_witness_create(kTestNonce, kTestKey);
    if (!w) return false;
    p18_witness_record_action(w, 0, 1, 5'000'000'000ull);
    p18_witness_record_action(w, 0, 0, 4'999'000'000ull);  // regression 1
    p18_witness_record_action(w, 0, 0, 5'000'000'000ull);  // equal ts 2
    p18_witness_record_action(w, 0, 0, 0ull);              // zero ts 3
    p18_witness_record_action(w, 0, 0, 5'030'000'000ull);  // valid
    p18_witness_record_mouse_delta(w, 4, 2, 5'040'000'000ull);
    p18_witness_record_mouse_delta(w, 4, 2, 5'035'000'000ull);  // regression 4
    P18WitnessEpoch ep{};
    const int ok = p18_witness_seal_epoch(w, &ep);
    p18_witness_destroy(w);
    const bool finite = std::isfinite(ep.min_ipi_std_us) && std::isfinite(ep.min_dwell_std_us) &&
                        std::isfinite(ep.dir_entropy_bits) && std::isfinite(ep.step_entropy_bits);
    return ok == 1 && finite && ep.risk_flags == P18_RISK_NONE && ep.monotonic_anomaly_count == 4u;
}

bool test_queue_integration() {
    void* q = p18_pulse_create();
    void* w = p18_witness_create(kTestNonce, kTestKey);
    if (!q || !w) return false;
    if (!p18_witness_attach_queue(q, w)) return false;
    uint64_t ts = 1'000'000'000ull;
    for (uint32_t i = 0; i < 4; ++i) {
        if (!p18_pulse_push(q, {ts, i * 2 + 1, 1})) return false;
        ts += 25'000'000ull;
        if (!p18_pulse_push(q, {ts, i * 2 + 2, 2})) return false;
        ts += 45'000'000ull;
    }
    P18Pulse p{};
    int popped = 0;
    while (p18_pulse_pop(q, &p)) {
        ++popped;
    }
    P18WitnessEpoch ep{};
    const int sealed = p18_witness_seal_epoch(w, &ep);
    const int detached = p18_witness_attach_queue(q, nullptr);
    p18_witness_destroy(w);
    p18_pulse_destroy(q);
    return popped == 8 && sealed == 1 && detached == 1 && ep.action_samples == 8u;
}

struct PerfReport {
    uint64_t allocs = 0;
    double avg_ns = 0.0;
};

PerfReport test_zero_alloc_hot_path() {
    void* w = p18_witness_create(kTestNonce, kTestKey);
    constexpr int kIters = 100'000;
    uint64_t ts = 1'000'000'000ull;
    g_alloc_count.store(0, std::memory_order_relaxed);
    g_track_allocs.store(true, std::memory_order_release);
    const auto t0 = std::chrono::steady_clock::now();
    for (int i = 0; i < kIters; ++i) {
        p18_witness_record_action(w, static_cast<uint32_t>(i & 7), static_cast<uint8_t>(i & 1), ts);
        p18_witness_record_mouse_delta(w, (i % 9) - 4, (i % 7) - 3, ts);
        ts += 1'000'000ull;
    }
    const auto t1 = std::chrono::steady_clock::now();
    g_track_allocs.store(false, std::memory_order_release);
    const uint64_t allocs = g_alloc_count.load(std::memory_order_relaxed);
    p18_witness_destroy(w);
    const double total_ns =
        static_cast<double>(std::chrono::duration_cast<std::chrono::nanoseconds>(t1 - t0).count());
    return {allocs, total_ns / static_cast<double>(kIters * 2)};
}

bool verify_epoch_chain(const std::vector<P18WitnessEpoch>& chain, uint64_t expected_samples) {
    uint8_t prev[32]{};
    uint64_t actions = 0, motions = 0;
    for (size_t i = 0; i < chain.size(); ++i) {
        const auto& ep = chain[i];
        const bool fin = std::isfinite(ep.min_ipi_std_us) && std::isfinite(ep.min_dwell_std_us) &&
                         std::isfinite(ep.periodic_stability_ratio) &&
                         std::isfinite(ep.dir_entropy_bits) && std::isfinite(ep.step_entropy_bits);
        if (ep.seq != i + 1 || !fin || p18_witness_verify_epoch(&ep, prev, kTestKey) != 1) {
            return false;
        }
        actions += ep.action_samples;
        motions += ep.motion_samples;
        std::memcpy(prev, ep.digest, 32);
    }
    return actions == expected_samples && motions == expected_samples;
}

bool test_concurrent_seal_stress() {
    void* w = p18_witness_create(kTestNonce, kTestKey);
    if (!w) return false;
    constexpr size_t kSeals = 1500u;
    std::atomic<bool> ready{false};
    std::atomic<bool> stop{false};
    uint64_t produced = 0;
    std::vector<P18WitnessEpoch> chain;
    chain.reserve(kSeals + 1u);
    std::thread producer([&]() {
        ready.store(true, std::memory_order_release);
        uint64_t ts = 1'000'000'000ull;
        while (!stop.load(std::memory_order_relaxed) || produced < 10'000u) {
            const uint32_t i = static_cast<uint32_t>(produced);
            p18_witness_record_action(w, i & 7u, static_cast<uint8_t>(i & 1u), ts);
            p18_witness_record_mouse_delta(w, static_cast<int32_t>(i % 7u) + 1,
                                           static_cast<int32_t>(i % 5u) - 2, ts);
            ts += 500'000ull;
            ++produced;
        }
    });
    while (!ready.load(std::memory_order_acquire)) {}
    bool ok = true;
    for (size_t i = 0; i < kSeals && ok; ++i) {
        P18WitnessEpoch ep{};
        ok = (p18_witness_seal_epoch(w, &ep) == 1);
        if (ok) chain.push_back(ep);
    }
    stop.store(true, std::memory_order_release);
    producer.join();
    P18WitnessEpoch tail{};
    ok = ok && (p18_witness_seal_epoch(w, &tail) == 1);
    if (ok) chain.push_back(tail);
    p18_witness_destroy(w);
    return ok && chain.size() == kSeals + 1u && verify_epoch_chain(chain, produced);
}

}  // namespace

int main() {
    const bool sha_ok = test_sha256_vectors();
    const bool hmac_ok = test_rfc4231_hmac_vectors();
    const bool chain_ok = test_hmac_chain_and_tamper();
    const bool mono_ok = test_monotonic_regression();
    const bool queue_ok = test_queue_integration();
    const bool conc_ok = test_concurrent_seal_stress();

    std::mt19937_64 rng(0x170C0FFEE2026ull);
    constexpr double kPeriods[5] = {10.0, 16.0, 33.0, 50.0, 100.0};
    int macro_total = 0, macro_detected = 0;
    for (int i = 0; i < 750; ++i) {
        ++macro_total;
        if (run_macro_key_sample(rng, kPeriods[i % 5], static_cast<uint32_t>(i % 8))) ++macro_detected;
    }
    for (int i = 0; i < 250; ++i) {
        ++macro_total;
        if (run_macro_mouse_sample(rng)) ++macro_detected;
    }
    int human_total = 0, human_fp = 0;
    for (int i = 0; i < 750; ++i) {
        ++human_total;
        if (run_human_combo_sample(rng)) ++human_fp;
    }
    for (int i = 0; i < 250; ++i) {
        ++human_total;
        if (run_human_mouse_sample(rng)) ++human_fp;
    }

    const PerfReport perf = test_zero_alloc_hot_path();
    const double tp_rate = 100.0 * static_cast<double>(macro_detected) / static_cast<double>(macro_total);
    const double fp_rate = 100.0 * static_cast<double>(human_fp) / static_cast<double>(human_total);

    std::printf(
        "{\"sha256_vectors\":%s,\"rfc4231_hmac_vectors\":%s,\"hmac_chain_tamper\":%s,"
        "\"monotonic_regression\":%s,\"queue_integration\":%s,\"concurrent_seal_stress\":%s,"
        "\"macro_detected\":%d,\"macro_total\":%d,\"macro_detection_pct\":%.2f,"
        "\"human_false_positives\":%d,\"human_total\":%d,\"human_fp_pct\":%.2f,"
        "\"hot_path_allocs\":%llu,\"hot_path_avg_ns\":%.2f}\n",
        sha_ok ? "true" : "false", hmac_ok ? "true" : "false", chain_ok ? "true" : "false",
        mono_ok ? "true" : "false", queue_ok ? "true" : "false", conc_ok ? "true" : "false",
        macro_detected, macro_total, tp_rate, human_fp, human_total, fp_rate,
        static_cast<unsigned long long>(perf.allocs), perf.avg_ns);

#if defined(__SANITIZE_THREAD__)
    const bool perf_ok = (perf.allocs == 0);
#else
    const bool perf_ok = (perf.allocs == 0 && perf.avg_ns < 500.0);
#endif
    const bool pass = sha_ok && hmac_ok && chain_ok && mono_ok && queue_ok && conc_ok &&
                      tp_rate >= 99.0 && human_fp == 0 && perf_ok;
    return pass ? 0 : 1;
}
