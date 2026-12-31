// 【模块职责】独立 C++ ASan/UBSan 畸形封包边界靶场，使用 exact-sized 堆缓冲验证回放与录制 C ABI 零越界与零哨兵污染。
// 【上游入口与下游输出】由 l162_replay_asan_gate.py 以 -fsanitize=address,undefined 编译并执行，输出 JSON 汇总回执。
// 【线程模型与不变量】单线程确定性执行，与 replay_check.cpp 并发 seqlock 基准解耦；任何拒绝用例不得改写输出缓冲。
// 【安全修改指南（供人类与轻量 AI 阅读）】仅调用公开 C ABI 与只读常量；不得在此进程内直接触发只读头文件 Storage::end(0) 崩溃。
#include "zenith_bridge.h"
#include "../zenith/physics/duel_packet.hpp"
#include <algorithm>
#include <array>
#include <cstdint>
#include <cstring>
#include <iostream>
#include <limits>
#include <map>
#include <memory>
#include <string>
#include <vector>

namespace
{
namespace clip = zenith::duel::clip;
using zenith::duel::Field;
using zenith::duel::frameBytes;
using zenith::duel::maxHp;
using zenith::duel::maxLoss;
using zenith::duel::maxRewind;
using zenith::duel::comboLifetime;

constexpr std::uint8_t kPlaySentinel = 0xAB;
constexpr std::uint8_t kClipSentinel = 0x55;

void store64(std::uint8_t *dst, std::uint64_t value)
{
    clip::store(dst, static_cast<clip::Word32>(value & 0xFFFFFFFFULL));
    clip::store(dst + 4, static_cast<clip::Word32>(value >> 32));
}

void storeDouble(std::uint8_t *dst, double value)
{
    store64(dst, zenith::bits::copy<std::uint64_t>(value));
}

void reseal(std::vector<std::uint8_t> &buf)
{
    if (buf.size() < clip::header)
    {
        return;
    }
    const auto bodyLen = static_cast<unsigned>(buf.size() - clip::header);
    const auto sum = clip::crc(buf.data() + clip::header, bodyLen, clip::crc(buf.data(), clip::header - 4));
    clip::store(buf.data() + 28, sum);
}

struct Runner
{
    unsigned passed = 0;
    unsigned failed = 0;
    std::map<std::string, unsigned> categoryPassed;
    std::map<std::string, unsigned> categoryFailed;
    std::vector<std::string> failures;

    void record(const std::string &category, const std::string &name, bool ok, const std::string &detail = "")
    {
        if (ok)
        {
            ++passed;
            ++categoryPassed[category];
        }
        else
        {
            ++failed;
            ++categoryFailed[category];
            failures.push_back(category + "/" + name + (detail.empty() ? "" : (": " + detail)));
            std::cerr << "[FAIL] " << category << "/" << name;
            if (!detail.empty())
            {
                std::cerr << ": " << detail;
            }
            std::cerr << "\n";
        }
    }

    void expectRejectPlay(const std::string &category, const std::string &name,
                          const std::vector<std::uint8_t> &packet,
                          unsigned declaredSize, unsigned mode, unsigned outCap)
    {
        std::unique_ptr<std::uint8_t[]> exactIn(new std::uint8_t[packet.size()]);
        if (!packet.empty())
        {
            std::memcpy(exactIn.get(), packet.data(), packet.size());
        }
        std::unique_ptr<std::uint8_t[]> exactOut(new std::uint8_t[outCap]);
        if (outCap > 0)
        {
            std::memset(exactOut.get(), kPlaySentinel, outCap);
        }
        const unsigned rc = kpu_duel_play(exactIn.get(), declaredSize, mode, exactOut.get(), outCap);
        bool clean = true;
        for (unsigned i = 0; i < outCap; ++i)
        {
            if (exactOut[i] != kPlaySentinel)
            {
                clean = false;
                break;
            }
        }
        record(category, name, rc == 0 && clean,
               rc != 0 ? ("expected rc==0, got " + std::to_string(rc))
                       : (!clean ? "output sentinel modified" : ""));
    }

    void expectRejectPlayRawPtr(const std::string &category, const std::string &name,
                                const std::uint8_t *src, unsigned size, unsigned mode,
                                std::uint8_t *dst, unsigned cap, bool checkSentinel)
    {
        if (dst && cap > 0 && checkSentinel)
        {
            std::memset(dst, kPlaySentinel, cap);
        }
        const unsigned rc = kpu_duel_play(src, size, mode, dst, cap);
        bool clean = true;
        if (dst && cap > 0 && checkSentinel)
        {
            for (unsigned i = 0; i < cap; ++i)
            {
                if (dst[i] != kPlaySentinel)
                {
                    clean = false;
                    break;
                }
            }
        }
        record(category, name, rc == 0 && clean,
               rc != 0 ? ("expected rc==0, got " + std::to_string(rc))
                       : (!clean ? "output sentinel modified" : ""));
    }
};

struct RecordedClip
{
    std::vector<std::uint8_t> packet;
    std::vector<std::uint8_t> expectedStates;
    unsigned count = 0;
    unsigned last = 0;
};

RecordedClip captureClip(unsigned totalTicks, unsigned clipCount)
{
    RecordedClip out;
    out.count = clipCount;
    out.last = totalTicks;
    KpuDuel *room = kpu_duel_create(1001, 2002, 0);
    if (!room || !kpu_duel_record(room))
    {
        if (room)
        {
            kpu_duel_release(room);
        }
        return out;
    }
    std::vector<std::uint8_t> frame(frameBytes);
    const unsigned firstWanted = totalTicks - clipCount + 1;
    for (unsigned tick = 1; tick <= totalTicks; ++tick)
    {
        const unsigned a = (tick % 3) | ((tick % 17 == 0) ? 16U : 0U) | (80U << 8) | (15U << 19);
        const unsigned b = ((tick % 3) << 2) | ((tick % 23 == 0) ? 32U : 0U) | (120U << 8) | (20U << 19);
        if (!kpu_duel_step(room, a, b))
        {
            kpu_duel_release(room);
            return {};
        }
        if (tick >= firstWanted)
        {
            if (kpu_duel_history(room, tick, frame.data(), frameBytes) != frameBytes)
            {
                kpu_duel_release(room);
                return {};
            }
            out.expectedStates.insert(out.expectedStates.end(), frame.begin(), frame.end());
        }
    }
    std::vector<std::uint8_t> buf(clip::capacity(clip::maximum), kClipSentinel);
    const unsigned wrote = kpu_duel_clip(room, clipCount, buf.data(), static_cast<unsigned>(buf.size()));
    kpu_duel_release(room);
    if (wrote > 0)
    {
        out.packet.assign(buf.begin(), buf.begin() + wrote);
    }
    return out;
}

void testValidBaselines(Runner &runner, const RecordedClip &shortClip,
                        const RecordedClip &midClip, const RecordedClip &fullClip)
{
    auto verifyOne = [&](const std::string &name, const RecordedClip &c) {
        const unsigned expectedBytes = c.count * frameBytes;
        std::unique_ptr<std::uint8_t[]> exactIn(new std::uint8_t[c.packet.size()]);
        std::memcpy(exactIn.get(), c.packet.data(), c.packet.size());
        std::vector<std::uint8_t> out(expectedBytes, kPlaySentinel);
        const unsigned wrote = kpu_duel_play(exactIn.get(), static_cast<unsigned>(c.packet.size()),
                                             0, out.data(), expectedBytes);
        const bool ok = !c.packet.empty() && wrote == expectedBytes && out == c.expectedStates;
        runner.record("valid_baseline", name, ok,
                      ok ? "" : ("wrote=" + std::to_string(wrote) + " expected=" + std::to_string(expectedBytes)));
    };
    verifyOne("base0_short_5_frames", shortClip);
    verifyOne("mid_range_60_frames", midClip);
    verifyOne("full_window_600_frames", fullClip);
}

void testNullAndCapacity(Runner &runner, const RecordedClip &midClip)
{
    const unsigned required = midClip.count * frameBytes;
    std::vector<std::uint8_t> outBuf(required, kPlaySentinel);
    runner.expectRejectPlayRawPtr("null_and_capacity", "null_src_size_0",
                                  nullptr, 0, 0, outBuf.data(), required, true);
    runner.expectRejectPlayRawPtr("null_and_capacity", "null_src_size_32",
                                  nullptr, 32, 0, outBuf.data(), required, true);
    runner.expectRejectPlayRawPtr("null_and_capacity", "null_src_size_15652",
                                  nullptr, clip::capacity(clip::maximum), 0, outBuf.data(), required, true);
    runner.expectRejectPlayRawPtr("null_and_capacity", "null_dst_valid_src",
                                  midClip.packet.data(), static_cast<unsigned>(midClip.packet.size()),
                                  0, nullptr, required, false);
    runner.expectRejectPlayRawPtr("null_and_capacity", "null_src_and_dst",
                                  nullptr, 32, 0, nullptr, 0, false);
    runner.expectRejectPlay("null_and_capacity", "cap_0",
                            midClip.packet, static_cast<unsigned>(midClip.packet.size()), 0, 0);
    runner.expectRejectPlay("null_and_capacity", "cap_required_minus_1",
                            midClip.packet, static_cast<unsigned>(midClip.packet.size()), 0, required - 1);
    runner.expectRejectPlay("null_and_capacity", "cap_10",
                            midClip.packet, static_cast<unsigned>(midClip.packet.size()), 0, 10);
    runner.expectRejectPlay("null_and_capacity", "mode_3",
                            midClip.packet, static_cast<unsigned>(midClip.packet.size()), 3, required);
    runner.expectRejectPlay("null_and_capacity", "mode_0xFFFFFFFF",
                            midClip.packet, static_cast<unsigned>(midClip.packet.size()), 0xFFFFFFFFU, required);
}

void testTruncatedStreams(Runner &runner, const RecordedClip &midClip)
{
    const unsigned required = midClip.count * frameBytes;
    // size = 0..32 byte-by-byte truncation (33 cases)
    for (unsigned sz = 0; sz <= 32; ++sz)
    {
        std::vector<std::uint8_t> trunc(midClip.packet.begin(), midClip.packet.begin() + sz);
        runner.expectRejectPlay("truncated_streams", "header_trunc_" + std::to_string(sz),
                                trunc, sz, 0, required);
    }
    // Mid-body truncations: un-resealed and resealed variants
    const unsigned fullSize = static_cast<unsigned>(midClip.packet.size());
    const std::array<unsigned, 5> cuts = {33, 100, 336, fullSize - 20, fullSize - 1};
    for (unsigned cut : cuts)
    {
        std::vector<std::uint8_t> rawTrunc(midClip.packet.begin(), midClip.packet.begin() + cut);
        runner.expectRejectPlay("truncated_streams", "mid_raw_" + std::to_string(cut),
                                rawTrunc, cut, 0, required);
        std::vector<std::uint8_t> resealedTrunc = rawTrunc;
        clip::store(resealedTrunc.data() + 4, cut);
        reseal(resealedTrunc);
        runner.expectRejectPlay("truncated_streams", "mid_resealed_" + std::to_string(cut),
                                resealedTrunc, cut, 0, required);
    }
}

void testTrailingAndOversized(Runner &runner, const RecordedClip &midClip)
{
    const unsigned required = midClip.count * frameBytes;
    {
        std::vector<std::uint8_t> trailing = midClip.packet;
        trailing.push_back(0x42);
        runner.expectRejectPlay("trailing_and_oversized", "trailing_1B_raw",
                                trailing, static_cast<unsigned>(trailing.size()), 0, required);
        std::vector<std::uint8_t> trailingResealed = trailing;
        reseal(trailingResealed);
        runner.expectRejectPlay("trailing_and_oversized", "trailing_1B_resealed",
                                trailingResealed, static_cast<unsigned>(trailingResealed.size()), 0, required);
        std::vector<std::uint8_t> trailingBytesUpdated = trailing;
        clip::store(trailingBytesUpdated.data() + 4, static_cast<unsigned>(trailingBytesUpdated.size()));
        reseal(trailingBytesUpdated);
        runner.expectRejectPlay("trailing_and_oversized", "trailing_1B_bytes_updated_resealed",
                                trailingBytesUpdated, static_cast<unsigned>(trailingBytesUpdated.size()), 0, required);
    }
    {
        const unsigned overSize = clip::capacity(clip::maximum) + 1;
        std::vector<std::uint8_t> oversized(overSize, 0xCC);
        std::memcpy(oversized.data(), midClip.packet.data(), clip::header);
        clip::store(oversized.data() + 4, overSize);
        reseal(oversized);
        runner.expectRejectPlay("trailing_and_oversized", "oversized_capacity_max_plus_1",
                                oversized, overSize, 0, required);
    }
    {
        // 32-byte exact-sized heap buffer declaring size=0xFFFFFFFFU to kpu_duel_play:
        // open() must reject size > capacity(maximum) before touching memory past 32 bytes.
        std::vector<std::uint8_t> buf32(midClip.packet.begin(), midClip.packet.begin() + 32);
        clip::store(buf32.data() + 4, 0xFFFFFFFFU);
        reseal(buf32);
        runner.expectRejectPlay("trailing_and_oversized", "buf32_declared_size_0xFFFFFFFF",
                                buf32, 0xFFFFFFFFU, 0, required);
    }
}

void testHeaderAttacks(Runner &runner, const RecordedClip &midClip)
{
    const unsigned required = midClip.count * frameBytes;
    const unsigned origBytes = clip::load(midClip.packet.data() + 4);
    const unsigned origLast = clip::load(midClip.packet.data() + 8);
    const unsigned origCount = clip::load(midClip.packet.data() + 12);
    const unsigned origBase = clip::load(midClip.packet.data() + 16);
    const unsigned origHistory = clip::load(midClip.packet.data() + 20);
    const unsigned origWarm = clip::load(midClip.packet.data() + 24);

    auto mutateHeader = [&](const std::string &name, unsigned offset, clip::Word32 val) {
        std::vector<std::uint8_t> copy = midClip.packet;
        clip::store(copy.data() + offset, val);
        if (copy == midClip.packet)
        {
            runner.record("header_attacks", name, false, "mutation was a no-op");
            return;
        }
        reseal(copy);
        runner.expectRejectPlay("header_attacks", name, copy, static_cast<unsigned>(copy.size()), 0, required);
    };

    // Magic / version
    mutateHeader("magic_DLR2", 0, 0x32524c44U);
    mutateHeader("magic_DLR0", 0, 0x30524c44U);
    mutateHeader("magic_0", 0, 0U);
    mutateHeader("magic_0xFFFFFFFF", 0, 0xFFFFFFFFU);

    // bytes (offset 4)
    mutateHeader("bytes_0", 4, 0U);
    mutateHeader("bytes_31", 4, 31U);
    mutateHeader("bytes_minus_1", 4, origBytes - 1U);
    mutateHeader("bytes_plus_1", 4, origBytes + 1U);
    mutateHeader("bytes_0x7FFFFFFF", 4, 0x7FFFFFFFU);
    mutateHeader("bytes_0xFFFFFFFF", 4, 0xFFFFFFFFU);

    // last (offset 8)
    mutateHeader("last_0", 8, 0U);
    mutateHeader("last_lt_count", 8, origCount - 1U);
    mutateHeader("last_day_plus_1", 8, clip::day + 1U);
    mutateHeader("last_0x7FFFFFFF", 8, 0x7FFFFFFFU);
    mutateHeader("last_0xFFFFFFFF", 8, 0xFFFFFFFFU);

    // count (offset 12)
    mutateHeader("count_0", 12, 0U);
    mutateHeader("count_601", 12, 601U);
    mutateHeader("count_gt_last", 12, origLast + 1U);
    mutateHeader("count_0x7FFFFFFF", 12, 0x7FFFFFFFU);
    mutateHeader("count_0xFFFFFFFF", 12, 0xFFFFFFFFU);

    // base (offset 16)
    mutateHeader("base_unaligned", 16, origBase + 1U);
    mutateHeader("base_shifted_30", 16, origBase + 30U);
    mutateHeader("base_0x7FFFFFFF", 16, 0x7FFFFFFFU);
    mutateHeader("base_0xFFFFFFFF", 16, 0xFFFFFFFFU);

    // history (offset 20)
    mutateHeader("history_0", 20, 0U);
    mutateHeader("history_minus_1", 20, origHistory - 1U);
    mutateHeader("history_11", 20, 11U);
    mutateHeader("history_0xFFFFFFFF", 20, 0xFFFFFFFFU);

    // warm (offset 24)
    mutateHeader("warm_plus_1", 24, origWarm + 1U);
    mutateHeader("warm_30", 24, 30U);
    mutateHeader("warm_0xFFFFFFFF", 24, 0xFFFFFFFFU);
}

void testInvalidFloats(Runner &runner, const RecordedClip &midClip)
{
    // 2 actors * 6 double fields * 8 invalid patterns = 96 cases
    const unsigned required = midClip.count * frameBytes;
    const std::array<std::pair<const char *, unsigned>, 2> actors = {{
        {"left", clip::header + 48},
        {"right", clip::header + 176},
    }};
    const std::array<const char *, 6> fieldNames = {"x", "z", "y", "vx", "vz", "vy"};
    const std::array<std::pair<const char *, std::uint64_t>, 8> patterns = {{
        {"qNaN", 0x7ff8000000000000ULL},
        {"sNaN", 0x7ff0000000000001ULL},
        {"neg_qNaN", 0xfff8000000000000ULL},
        {"pos_Inf", 0x7ff0000000000000ULL},
        {"neg_Inf", 0xfff0000000000000ULL},
        {"gt_1000", zenith::bits::copy<std::uint64_t>(1000.0001)},
        {"lt_neg1000", zenith::bits::copy<std::uint64_t>(-1000.0001)},
        {"DBL_MAX", 0x7fefffffffffffffULL},
    }};

    for (const auto &[actorName, actorOffset] : actors)
    {
        for (unsigned f = 0; f < fieldNames.size(); ++f)
        {
            const unsigned fieldOffset = actorOffset + 8 + f * 8;
            for (const auto &[patName, bits] : patterns)
            {
                std::vector<std::uint8_t> copy = midClip.packet;
                store64(copy.data() + fieldOffset, bits);
                reseal(copy);
                const std::string caseName = std::string(actorName) + "_" + fieldNames[f] + "_" + patName;
                runner.expectRejectPlay("invalid_floats", caseName, copy,
                                        static_cast<unsigned>(copy.size()), 0, required);
            }
        }
    }
}

void testDeepFieldAttacks(Runner &runner, const RecordedClip &midClip, const RecordedClip &shortClip)
{
    const unsigned midReq = midClip.count * frameBytes;
    const unsigned shortReq = shortClip.count * frameBytes;

    auto runMidMutated = [&](const std::string &name, auto mutator) {
        std::vector<std::uint8_t> copy = midClip.packet;
        mutator(copy);
        if (copy == midClip.packet)
        {
            runner.record("deep_field_attacks", name, false, "mutation was a no-op");
            return;
        }
        reseal(copy);
        runner.expectRejectPlay("deep_field_attacks", name, copy,
                                static_cast<unsigned>(copy.size()), 0, midReq);
    };

    // Bad DUL1 magic
    runMidMutated("dul1_magic_0", [](auto &b) { clip::store(b.data() + clip::header, 0U); });
    runMidMutated("dul1_magic_DUL2", [](auto &b) { clip::store(b.data() + clip::header, 0x324c5544U); });

    // tick = UINT64_MAX and wrong tick
    runMidMutated("dul1_tick_UINT64_MAX", [](auto &b) { store64(b.data() + clip::header + 4, UINT64_MAX); });
    runMidMutated("dul1_tick_mismatch", [](auto &b) { store64(b.data() + clip::header + 4, 999999ULL); });

    // counts[0] overflow
    runMidMutated("count0_overflow_limit_plus_1", [](auto &b) {
        clip::store(b.data() + clip::header + 12, clip::day * 16U + 1U);
    });
    runMidMutated("count0_overflow_0xFFFFFFFF", [](auto &b) {
        clip::store(b.data() + clip::header + 12, 0xFFFFFFFFU);
    });

    // UID attacks
    const unsigned leftOff = clip::header + 48;
    const unsigned rightOff = clip::header + 176;
    runMidMutated("uid_left_0", [&](auto &b) { store64(b.data() + leftOff, 0ULL); });
    runMidMutated("uid_right_0", [&](auto &b) { store64(b.data() + rightOff, 0ULL); });
    runMidMutated("uid_left_gt_INT64_MAX", [&](auto &b) {
        store64(b.data() + leftOff, static_cast<std::uint64_t>(INT64_MAX) + 1ULL);
    });
    runMidMutated("uid_right_UINT64_MAX", [&](auto &b) { store64(b.data() + rightOff, UINT64_MAX); });
    runMidMutated("uid_duplicate_left_right", [&](auto &b) {
        const auto uid = clip::wide(b.data() + leftOff);
        store64(b.data() + rightOff, uid);
    });
    // History frame 1 UID mismatch with root frame 0
    runMidMutated("uid_history_frame1_left_mismatch", [&](auto &b) {
        store64(b.data() + clip::header + frameBytes + 48, 7777ULL);
    });
    runMidMutated("uid_history_frame1_right_mismatch", [&](auto &b) {
        store64(b.data() + clip::header + frameBytes + 176, 8888ULL);
    });

    // All 18 actor.state fields individually exceeding limits
    constexpr std::array<clip::Word32, 18> limits = {
        maxHp, 100, clip::day, 5, 3, 1, 5, 8, 24, clip::day, maxLoss, comboLifetime,
        28, 2700, 2, 63, maxRewind, 0x03ffffffU,
    };
    for (unsigned i = 0; i < limits.size(); ++i)
    {
        runMidMutated("actor_state_limit_" + std::to_string(i), [&](auto &b) {
            clip::store(b.data() + leftOff + 56 + 4 * i, limits[i] + 1U);
        });
    }

    // Invalid input bitfields in actor.state[Word]
    const unsigned wordOff = leftOff + 56 + 4 * Field::Word;
    runMidMutated("actor_word_left_and_right", [&](auto &b) { clip::store(b.data() + wordOff, 0x3U); });
    runMidMutated("actor_word_up_and_down", [&](auto &b) { clip::store(b.data() + wordOff, 0xCU); });
    runMidMutated("actor_word_rtt_2001", [&](auto &b) { clip::store(b.data() + wordOff, 2001U << 8); });
    runMidMutated("actor_word_interp_101", [&](auto &b) { clip::store(b.data() + wordOff, 101U << 19); });

    // base == 0 frame attacks: Lag > tick and initial coordinate tamper
    auto runShortMutated = [&](const std::string &name, auto mutator) {
        std::vector<std::uint8_t> copy = shortClip.packet;
        mutator(copy);
        if (copy == shortClip.packet)
        {
            runner.record("deep_field_attacks", name, false, "mutation was a no-op");
            return;
        }
        reseal(copy);
        runner.expectRejectPlay("deep_field_attacks", name, copy,
                                static_cast<unsigned>(copy.size()), 0, shortReq);
    };
    runShortMutated("base0_left_lag_gt_tick", [&](auto &b) {
        clip::store(b.data() + leftOff + 56 + 4 * Field::Lag, 1U);
    });
    runShortMutated("base0_right_lag_gt_tick", [&](auto &b) {
        clip::store(b.data() + rightOff + 56 + 4 * Field::Lag, 1U);
    });
    runShortMutated("base0_initial_left_x_tamper", [&](auto &b) {
        storeDouble(b.data() + leftOff + 8, -0.64);
    });
    runShortMutated("base0_initial_right_x_tamper", [&](auto &b) {
        storeDouble(b.data() + rightOff + 8, 0.64);
    });

    // Recorded step row invalid input words & corrupted step CRC
    const unsigned historyCount = clip::load(midClip.packet.data() + 20);
    const unsigned recordsOff = clip::header + historyCount * frameBytes;
    runMidMutated("record_left_word_lr", [&](auto &b) { clip::store(b.data() + recordsOff, 0x3U); });
    runMidMutated("record_right_word_ud", [&](auto &b) { clip::store(b.data() + recordsOff + 4, 0xCU); });
    runMidMutated("record_left_word_rtt_2001", [&](auto &b) { clip::store(b.data() + recordsOff, 2001U << 8); });
    runMidMutated("record_right_word_interp_101", [&](auto &b) { clip::store(b.data() + recordsOff + 4, 101U << 19); });
    runMidMutated("record_step_crc_mismatch", [&](auto &b) {
        const auto cur = clip::load(b.data() + recordsOff + 8);
        clip::store(b.data() + recordsOff + 8, cur ^ 0x1U);
    });
}

void testRecorderAndClipApi(Runner &runner)
{
    auto checkClipReject = [&](const std::string &name, const KpuDuel *room, unsigned count,
                               unsigned cap, bool nullDst = false) {
        std::vector<std::uint8_t> buf(cap, kClipSentinel);
        std::uint8_t *dst = nullDst ? nullptr : buf.data();
        const unsigned rc = kpu_duel_clip(room, count, dst, cap);
        bool clean = true;
        if (!nullDst)
        {
            clean = std::all_of(buf.begin(), buf.end(), [](auto v) { return v == kClipSentinel; });
        }
        runner.record("recorder_and_clip_api", name, rc == 0 && clean,
                      rc != 0 ? ("expected rc==0, got " + std::to_string(rc))
                              : (!clean ? "clip sentinel modified" : ""));
    };

    // nullptr room
    runner.record("recorder_and_clip_api", "record_null_room", kpu_duel_record(nullptr) == 0);
    checkClipReject("clip_null_room", nullptr, 1, clip::capacity(clip::maximum));

    // Unrecorded room
    KpuDuel *unrec = kpu_duel_create(301, 302, 0);
    checkClipReject("clip_unrecorded_room", unrec, 1, clip::capacity(clip::maximum));
    const bool steppedUnrec = (unrec != nullptr) && (kpu_duel_step(unrec, 0, 0) == 1);
    runner.record("recorder_and_clip_api", "record_after_step_rejected",
                  steppedUnrec && kpu_duel_record(unrec) == 0);
    kpu_duel_release(unrec);

    // Recorded room boundaries
    KpuDuel *room = kpu_duel_create(401, 402, 0);
    const bool armed = (room != nullptr) && (kpu_duel_record(room) == 1);
    runner.record("recorder_and_clip_api", "duplicate_record_rejected",
                  armed && kpu_duel_record(room) == 0);
    checkClipReject("clip_null_dst", room, 1, clip::capacity(clip::maximum), true);
    checkClipReject("clip_at_tick0_count1", room, 1, clip::capacity(clip::maximum));
    checkClipReject("clip_at_tick0_count0", room, 0, clip::capacity(clip::maximum));

    // Advance 1 tick -> exact packet size is 32 + 304 + 20 = 356 bytes
    const bool step1 = armed && (kpu_duel_step(room, 0, 0) == 1);
    checkClipReject("clip_count_601", room, 601, clip::capacity(clip::maximum));
    checkClipReject("clip_count_0xFFFFFFFF", room, 0xFFFFFFFFU, clip::capacity(clip::maximum));
    checkClipReject("clip_exact_cap_minus_1_355", room, 1, 355);

    std::vector<std::uint8_t> exact356(356, kClipSentinel);
    const unsigned wrote356 = step1 ? kpu_duel_clip(room, 1, exact356.data(), 356) : 0;
    std::vector<std::uint8_t> played356(frameBytes, kPlaySentinel);
    const unsigned playRc = (wrote356 == 356)
        ? kpu_duel_play(exact356.data(), 356, 0, played356.data(), frameBytes)
        : 0;
    runner.record("recorder_and_clip_api", "clip_exact_cap_356_accepted_and_playable",
                  wrote356 == 356 && playRc == frameBytes,
                  "wrote=" + std::to_string(wrote356) + " playRc=" + std::to_string(playRc));

    kpu_duel_release(room);
}

} // namespace

int main()
{
    Runner runner;
    const auto shortClip = captureClip(5, 5);
    const auto midClip = captureClip(120, 60);
    const auto fullClip = captureClip(650, 600);

    testValidBaselines(runner, shortClip, midClip, fullClip);
    testNullAndCapacity(runner, midClip);
    testTruncatedStreams(runner, midClip);
    testTrailingAndOversized(runner, midClip);
    testHeaderAttacks(runner, midClip);
    testInvalidFloats(runner, midClip);
    testDeepFieldAttacks(runner, midClip, shortClip);
    testRecorderAndClipApi(runner);

    // Read-only arithmetic observation (does NOT call Storage::end(0) in-process).
    const unsigned wrappedCapacity = clip::capacity(0xFFFFFFFFU);

    std::cout << "{\n";
    std::cout << "  \"passed\": " << runner.passed << ",\n";
    std::cout << "  \"failed\": " << runner.failed << ",\n";
    std::cout << "  \"total\": " << (runner.passed + runner.failed) << ",\n";
    std::cout << "  \"categories\": {\n";
    bool first = true;
    for (const auto &[cat, count] : runner.categoryPassed)
    {
        if (!first)
        {
            std::cout << ",\n";
        }
        first = false;
        const unsigned catFail = runner.categoryFailed.count(cat) ? runner.categoryFailed.at(cat) : 0;
        std::cout << "    \"" << cat << "\": {\"passed\": " << count << ", \"failed\": " << catFail << "}";
    }
    std::cout << "\n  },\n";
    std::cout << "  \"readonly_observations\": {\n";
    std::cout << "    \"clip_capacity_0xFFFFFFFF\": " << wrappedCapacity << ",\n";
    std::cout << "    \"clip_capacity_wraparound_detected\": " << (wrappedCapacity == 3632U ? "true" : "false") << ",\n";
    std::cout << "    \"storage_end_0_in_process_skipped\": true\n";
    std::cout << "  }\n";
    std::cout << "}\n";

    return runner.failed == 0 ? 0 : 1;
}
