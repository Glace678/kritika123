// 【模块职责】为超限伤害数字提供确定性过滤、优先级裁剪与临近同样式饱和合批，保障输入稳定落在 64 槽以内。
// 【上游入口与下游输出】接收原始活跃标签与无符号数值，输出最多 64 条严格唯一 serial 的合法条目供排版与批处理使用。
// 【线程模型与不变量】无全局可变状态，同输入逐位确定；<=64 原序直通，>64 按暴击/较新/大序号保活并用饱和加法守恒数值。
// 【安全修改指南】修改过滤或合并规则后，须用 ASan/UBSan 复跑 l168_hud_stress_verify.cpp 与 caption-layout-regression。
#pragma once
#include "coulomb_damage_hud.hpp"
#include <algorithm>
#include <array>
#include <cmath>
#include <cstddef>
#include <cstdint>
#include <limits>
#include <unordered_set>
#include <vector>

namespace zenith::overlay
{
struct HudDamageEntry
{
    KpuHudLabel label{};
    std::uint64_t value = 0;
};

inline std::uint64_t saturatingAdd(std::uint64_t a, std::uint64_t b)
{
    constexpr std::uint64_t maxValue = std::numeric_limits<std::uint64_t>::max();
    return a > maxValue - b ? maxValue : a + b;
}

inline std::size_t countGlyphSlots(std::uint64_t value, std::uint32_t style)
{
    std::size_t slots = 1;
    while (value >= 10u)
    {
        value /= 10u;
        ++slots;
    }
    if ((style & 8u) != 0u)
    {
        ++slots;
    }
    return slots;
}

inline bool isValidHudEntry(const HudDamageEntry &entry)
{
    const KpuHudLabel &label = entry.label;
    if (!std::isfinite(label.anchor[0]) || !std::isfinite(label.anchor[1]))
    {
        return false;
    }
    if (!std::isfinite(label.size[0]) || !std::isfinite(label.size[1]))
    {
        return false;
    }
    if (!std::isfinite(label.age) || !std::isfinite(label.lifetime))
    {
        return false;
    }
    if (label.placed == 1 && (!std::isfinite(label.center[0]) || !std::isfinite(label.center[1])))
    {
        return false;
    }
    Glyph probe{};
    return probe.prepare(label);
}

inline bool higherHudPriority(const HudDamageEntry &a, const HudDamageEntry &b)
{
    const bool specialA = (a.label.style & 16u) != 0u;
    const bool specialB = (b.label.style & 16u) != 0u;
    if (specialA != specialB)
    {
        return specialA;
    }
    if (a.label.age != b.label.age)
    {
        return a.label.age < b.label.age;
    }
    return a.label.serial > b.label.serial;
}

inline double anchorDistanceSquared(const KpuHudLabel &a, const KpuHudLabel &b)
{
    const double dx = a.anchor[0] - b.anchor[0];
    const double dy = a.anchor[1] - b.anchor[1];
    return dx * dx + dy * dy;
}

enum class StyleMatchTier
{
    ExactStyle,
    SameKind,
    AnyStyle,
};

inline bool matchesStyleTier(std::uint32_t survivorStyle, std::uint32_t overflowStyle, StyleMatchTier tier)
{
    if (tier == StyleMatchTier::ExactStyle)
    {
        return survivorStyle == overflowStyle;
    }
    if (tier == StyleMatchTier::SameKind)
    {
        return (survivorStyle & 7u) == (overflowStyle & 7u);
    }
    return true;
}

inline std::size_t findNearestSurvivorInTier(const HudDamageEntry *survivors, std::size_t survivorCount,
                                             const HudDamageEntry &overflow, StyleMatchTier tier)
{
    std::size_t bestIndex = survivorCount;
    double bestDist2 = std::numeric_limits<double>::infinity();
    for (std::size_t i = 0; i < survivorCount; ++i)
    {
        if (!matchesStyleTier(survivors[i].label.style, overflow.label.style, tier))
        {
            continue;
        }
        const double dist2 = anchorDistanceSquared(survivors[i].label, overflow.label);
        if (dist2 < bestDist2)
        {
            bestDist2 = dist2;
            bestIndex = i;
        }
    }
    return bestIndex;
}

inline std::size_t findMergeTarget(const HudDamageEntry *survivors, std::size_t survivorCount,
                                   const HudDamageEntry &overflow)
{
    constexpr StyleMatchTier tiers[] = {
        StyleMatchTier::ExactStyle,
        StyleMatchTier::SameKind,
        StyleMatchTier::AnyStyle,
    };
    for (StyleMatchTier tier : tiers)
    {
        const std::size_t found = findNearestSurvivorInTier(survivors, survivorCount, overflow, tier);
        if (found < survivorCount)
        {
            return found;
        }
    }
    return 0;
}

inline std::size_t collectFastPathEntries(const HudDamageEntry *input, std::size_t count,
                                          HudDamageEntry *output_64)
{
    CaptionSerials seenSerials{};
    std::size_t written = 0;
    for (std::size_t i = 0; i < count; ++i)
    {
        if (!isValidHudEntry(input[i]))
        {
            continue;
        }
        if (!seenSerials.insert(input[i].label.serial))
        {
            continue;
        }
        output_64[written++] = input[i];
    }
    return written;
}

inline std::vector<HudDamageEntry> collectValidUniqueEntries(const HudDamageEntry *input, std::size_t count)
{
    std::vector<HudDamageEntry> valid;
    valid.reserve(count);
    std::unordered_set<std::uint32_t> seenSerials;
    seenSerials.reserve(count);
    for (std::size_t i = 0; i < count; ++i)
    {
        if (!isValidHudEntry(input[i]))
        {
            continue;
        }
        if (!seenSerials.insert(input[i].label.serial).second)
        {
            continue;
        }
        valid.push_back(input[i]);
    }
    return valid;
}

inline void mergeOverflowEntries(const std::vector<HudDamageEntry> &valid, HudDamageEntry *output_64)
{
    constexpr std::size_t maxSlots = static_cast<std::size_t>(limit);
    std::array<std::uint64_t, limit> oldValues{};
    std::array<std::size_t, limit> oldSlots{};
    std::array<double, limit> perGlyphWidths{};
    for (std::size_t j = 0; j < maxSlots; ++j)
    {
        output_64[j] = valid[j];
        oldValues[j] = output_64[j].value;
        oldSlots[j] = countGlyphSlots(output_64[j].value, output_64[j].label.style);
        perGlyphWidths[j] = std::max(8.0, output_64[j].label.size[0] / static_cast<double>(oldSlots[j]));
    }
    for (std::size_t i = maxSlots; i < valid.size(); ++i)
    {
        const std::size_t target = findMergeTarget(output_64, maxSlots, valid[i]);
        output_64[target].value = saturatingAdd(output_64[target].value, valid[i].value);
    }
    for (std::size_t j = 0; j < maxSlots; ++j)
    {
        if (output_64[j].value <= oldValues[j])
        {
            continue;
        }
        const std::size_t newSlots = countGlyphSlots(output_64[j].value, output_64[j].label.style);
        if (newSlots > oldSlots[j])
        {
            output_64[j].label.size[0] = std::min(32768.0, perGlyphWidths[j] * static_cast<double>(newSlots));
            output_64[j].label.placed = 0u;
        }
    }
}

inline bool compactLabelsForGrid(const HudDamageEntry *input, std::size_t count,
                                 HudDamageEntry *output_64, std::size_t &out_count)
{
    out_count = 0;
    if (!output_64)
    {
        return false;
    }
    if (count == 0)
    {
        return true;
    }
    if (!input)
    {
        return false;
    }

    constexpr std::size_t maxSlots = static_cast<std::size_t>(limit);
    if (count <= maxSlots)
    {
        out_count = collectFastPathEntries(input, count, output_64);
        return true;
    }

    std::vector<HudDamageEntry> valid = collectValidUniqueEntries(input, count);
    if (valid.size() <= maxSlots)
    {
        std::copy(valid.begin(), valid.end(), output_64);
        out_count = valid.size();
        return true;
    }

    std::sort(valid.begin(), valid.end(), higherHudPriority);
    mergeOverflowEntries(valid, output_64);
    out_count = maxSlots;
    return true;
}
} // namespace zenith::overlay
