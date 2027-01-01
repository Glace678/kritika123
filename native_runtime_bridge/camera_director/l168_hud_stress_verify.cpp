// 【模块职责】在 ASan/UBSan 下对 L168 HUD 溢出守卫与排版/批处理全链路执行 64、66 与 500 并发压测验证。
// 【上游入口与下游输出】构造合法、畸形、饱和与全重合伤害标签，经 compactLabelsForGrid 后送入 Layout 与 Text 验证。
// 【线程模型与不变量】单线程确定性复现，校验零重叠、零 NaN、零越界、唯一 serial 与总伤害守恒。
// 【安全修改指南】使用 g++ -std=c++20 -O2 -fno-fast-math -fsanitize=address,undefined 编译运行，退出码 0 才算通过。
#include "caption_atlas.hpp"
#include "l168_hud_overflow_guard.hpp"
#include <array>
#include <cmath>
#include <cstdint>
#include <cstdio>
#include <cstring>
#include <limits>
#include <unordered_set>
#include <vector>

namespace
{
using zenith::overlay::CaptionSerials;
using zenith::overlay::Glyph;
using zenith::overlay::HudDamageEntry;
using zenith::overlay::Layout;
using zenith::overlay::Text;
using zenith::overlay::compactLabelsForGrid;
using zenith::overlay::limit;

struct PipelineCheck
{
    int relaxCode = 0;
    int spriteCount = 0;
    bool allFinite = false;
    bool allInBounds = false;
    bool zeroOverlap = false;
    bool uniqueSerials = false;
};

bool labelInBounds(const KpuHudLabel &v, double width, double height)
{
    const double hx = v.size[0] * v.scale * .5;
    const double hy = v.size[1] * v.scale * .5;
    return v.placed == 1
        && std::isfinite(v.center[0]) && std::isfinite(v.center[1]) && std::isfinite(v.scale)
        && v.center[0] - hx >= 0. && v.center[0] + hx <= width
        && v.center[1] - hy >= 0. && v.center[1] + hy <= height;
}

bool labelsOverlap(const KpuHudLabel &a, const KpuHudLabel &b)
{
    const double w = .5 * (a.size[0] * a.scale + b.size[0] * b.scale);
    const double h = .5 * (a.size[1] * a.scale + b.size[1] * b.scale);
    return std::abs(a.center[0] - b.center[0]) < w - 1e-9
        && std::abs(a.center[1] - b.center[1]) < h - 1e-9;
}

bool spriteIsFinite(const KpuHudSprite &s)
{
    for (int i = 0; i < 4; ++i)
    {
        if (!std::isfinite(s.rect[i]) || !std::isfinite(s.uv[i]))
        {
            return false;
        }
    }
    return s.glyph < 11u && s.serial != 0u;
}

int runHudRelax(KpuHudLabel *labels, std::size_t count, double width, double height)
{
    if (!labels || count == 0 || count > static_cast<std::size_t>(limit))
    {
        return -1;
    }
    Layout layout{};
    layout.count = static_cast<int>(count);
    layout.viewport = {width, height};
    if (!layout.prepare(labels))
    {
        return -1;
    }
    if (!layout.adjust())
    {
        return -2;
    }
    layout.commit(labels);
    return 1;
}

int runHudBatch(const KpuHudLabel *labels, const std::uint64_t *values, std::size_t count,
                KpuHudSprite *sprites, std::size_t capacity)
{
    if (!labels || !values || !sprites || count == 0 || count > static_cast<std::size_t>(limit))
    {
        return -1;
    }
    CaptionSerials serials{};
    Text text[limit];
    std::size_t total = 0;
    for (std::size_t i = 0; i < count; ++i)
    {
        if (!Glyph::validatesPlaced(labels[i]) || !serials.insert(labels[i].serial))
        {
            return -1;
        }
        text[i].format(values[i], (labels[i].style & 8u) != 0u);
        total += text[i].length;
    }
    if (capacity < total)
    {
        return -2;
    }
    for (std::size_t i = 0; i < count; ++i)
    {
        text[i].quads(labels[i], sprites);
        sprites += text[i].length;
    }
    return static_cast<int>(total);
}

PipelineCheck runFullPipeline(const HudDamageEntry *compacted, std::size_t count, double width, double height)
{
    PipelineCheck check{};
    std::array<KpuHudLabel, limit> labels{};
    std::array<std::uint64_t, limit> values{};
    std::unordered_set<std::uint32_t> seen;
    check.uniqueSerials = true;
    for (std::size_t i = 0; i < count; ++i)
    {
        labels[i] = compacted[i].label;
        values[i] = compacted[i].value;
        if (!seen.insert(labels[i].serial).second)
        {
            check.uniqueSerials = false;
        }
    }
    check.relaxCode = runHudRelax(labels.data(), count, width, height);
    if (check.relaxCode != 1)
    {
        return check;
    }
    check.allInBounds = true;
    check.zeroOverlap = true;
    for (std::size_t i = 0; i < count; ++i)
    {
        if (!labelInBounds(labels[i], width, height))
        {
            check.allInBounds = false;
        }
        for (std::size_t j = 0; j < i; ++j)
        {
            if (labelsOverlap(labels[i], labels[j]))
            {
                check.zeroOverlap = false;
            }
        }
    }
    std::array<KpuHudSprite, limit * 21> sprites{};
    check.spriteCount = runHudBatch(labels.data(), values.data(), count, sprites.data(), sprites.size());
    check.allFinite = check.spriteCount > 0;
    for (int i = 0; i < check.spriteCount; ++i)
    {
        if (!spriteIsFinite(sprites[i]))
        {
            check.allFinite = false;
        }
    }
    return check;
}

bool pipelinePassed(const PipelineCheck &c)
{
    return c.relaxCode == 1 && c.spriteCount > 0 && c.allFinite
        && c.allInBounds && c.zeroOverlap && c.uniqueSerials;
}

HudDamageEntry makeEntry(std::uint32_t serial, std::uint32_t style, double age,
                         double ax, double ay, std::uint64_t value)
{
    HudDamageEntry entry{};
    entry.label.serial = serial;
    entry.label.style = style;
    entry.label.age = age;
    entry.label.lifetime = 0.6;
    entry.label.anchor[0] = ax;
    entry.label.anchor[1] = ay;
    entry.label.size[0] = 34.;
    entry.label.size[1] = 16.;
    entry.value = value;
    return entry;
}

bool verifyFilteringAndEdgeCases()
{
    std::array<HudDamageEntry, limit> out{};
    std::size_t outCount = 99;
    if (compactLabelsForGrid(nullptr, 1, out.data(), outCount) || outCount != 0)
    {
        return false;
    }
    if (compactLabelsForGrid(out.data(), 0, nullptr, outCount) || outCount != 0)
    {
        return false;
    }
    if (!compactLabelsForGrid(nullptr, 0, out.data(), outCount) || outCount != 0)
    {
        return false;
    }

    const double nanVal = std::numeric_limits<double>::quiet_NaN();
    const double infVal = std::numeric_limits<double>::infinity();
    std::vector<HudDamageEntry> mixed;
    mixed.push_back(makeEntry(101, 0, 0.10, 200., 180., 50));
    mixed.push_back(makeEntry(102, 0, 0.10, nanVal, 180., 999));
    mixed.push_back(makeEntry(103, 0, 0.10, 200., infVal, 999));
    mixed.push_back(makeEntry(104, 0, 0.60, 200., 180., 999));
    mixed.push_back(makeEntry(105, 0, 0.75, 200., 180., 999));
    mixed.push_back(makeEntry(0, 0, 0.10, 200., 180., 999));
    mixed.push_back(makeEntry(101, 16, 0.05, 220., 180., 888));
    mixed.push_back(makeEntry(106, 5, 0.10, 200., 180., 999));
    mixed.push_back(makeEntry(108, 32, 0.10, 200., 180., 999));
    mixed.push_back(makeEntry(107, 16, 0.05, 260., 190., 70));

    if (!compactLabelsForGrid(mixed.data(), mixed.size(), out.data(), outCount))
    {
        return false;
    }
    return outCount == 2 && out[0].label.serial == 101 && out[0].value == 50
        && out[1].label.serial == 107 && out[1].value == 70;
}

bool verifyFullLoad64Passthrough()
{
    std::array<HudDamageEntry, limit> input{};
    for (std::size_t i = 0; i < input.size(); ++i)
    {
        const std::uint32_t serial = 300000u + 16384u * static_cast<std::uint32_t>(i);
        const std::uint32_t style = static_cast<std::uint32_t>(i % 5) + ((i % 2) ? 16u : 0u);
        input[i] = makeEntry(serial, style, 0.16, 160. + (i % 4), 90. + (i % 5), 100u + i);
        input[i].label.size[0] = 25.;
        input[i].label.size[1] = 12.;
        input[i].label.lifetime = 1.0;
    }
    std::array<HudDamageEntry, limit> out{};
    std::size_t outCount = 0;
    if (!compactLabelsForGrid(input.data(), input.size(), out.data(), outCount) || outCount != limit)
    {
        return false;
    }
    if (std::memcmp(input.data(), out.data(), sizeof(input)) != 0)
    {
        return false;
    }
    return pipelinePassed(runFullPipeline(out.data(), outCount, 640., 360.));
}

bool verifyDuel66Overflow()
{
    std::vector<HudDamageEntry> input;
    input.reserve(66);
    std::uint64_t expectedSum = 0;
    for (std::uint32_t tick = 1; tick <= 33; ++tick)
    {
        const double age = static_cast<double>(33 - tick) / 60.;
        for (std::uint32_t seat = 0; seat < 2; ++seat)
        {
            const std::uint64_t dmg = 120u + tick * 7u + seat * 13u;
            expectedSum += dmg;
            input.push_back(makeEntry(2u * tick + seat, 0u, age, 320. + seat * 180., 260. - age * 60., dmg));
        }
    }
    std::array<HudDamageEntry, limit> out{};
    std::size_t outCount = 0;
    if (!compactLabelsForGrid(input.data(), input.size(), out.data(), outCount) || outCount != limit)
    {
        return false;
    }
    std::uint64_t actualSum = 0;
    for (std::size_t i = 0; i < outCount; ++i)
    {
        actualSum += out[i].value;
    }
    return actualSum == expectedSum && pipelinePassed(runFullPipeline(out.data(), outCount, 1280., 720.));
}

bool verify500RandomStress()
{
    std::vector<HudDamageEntry> input;
    input.reserve(500);
    std::uint32_t rng = 0x1680BEEFu;
    std::uint64_t expectedSum = 0;
    std::size_t specialCount = 0;
    for (std::uint32_t i = 0; i < 500; ++i)
    {
        rng = rng * 1664525u + 1013904223u;
        const bool isSpecial = (i % 25u) == 0u;
        if (isSpecial)
        {
            ++specialCount;
        }
        const std::uint32_t kind = rng % 5u;
        const std::uint32_t style = kind + (isSpecial ? 24u : 0u);
        const double age = static_cast<double>((rng >> 8) % 590u) / 1000.;
        const double ax = 120. + static_cast<double>((rng >> 16) % 1040u);
        const double ay = 80. + static_cast<double>((rng >> 20) % 560u);
        const std::uint64_t dmg = 50u + (rng % 5000u);
        expectedSum += dmg;
        input.push_back(makeEntry(1000u + i, style, age, ax, ay, dmg));
    }

    std::array<HudDamageEntry, limit> out{};
    std::size_t outCount = 0;
    if (!compactLabelsForGrid(input.data(), input.size(), out.data(), outCount) || outCount != limit)
    {
        return false;
    }
    std::uint64_t actualSum = 0;
    std::size_t keptSpecial = 0;
    for (std::size_t i = 0; i < outCount; ++i)
    {
        actualSum += out[i].value;
        if ((out[i].label.style & 16u) != 0u)
        {
            ++keptSpecial;
        }
    }
    return actualSum == expectedSum && keptSpecial == specialCount
        && pipelinePassed(runFullPipeline(out.data(), outCount, 1280., 720.));
}

bool verify500Saturation()
{
    constexpr std::uint64_t maxU64 = std::numeric_limits<std::uint64_t>::max();
    std::vector<HudDamageEntry> satInput;
    satInput.reserve(500);
    for (std::uint32_t i = 0; i < 500; ++i)
    {
        const std::uint64_t dmg = (i < 100) ? (maxU64 - 5u) : 1000u;
        const std::uint32_t style = (i % 10 == 0) ? 24u : 0u;
        satInput.push_back(makeEntry(5000u + i, style, 0.1, 640., 360., dmg));
    }
    std::array<HudDamageEntry, limit> satOut{};
    std::size_t satCount = 0;
    if (!compactLabelsForGrid(satInput.data(), satInput.size(), satOut.data(), satCount) || satCount != limit)
    {
        return false;
    }
    bool sawSaturated = false;
    for (std::size_t i = 0; i < satCount; ++i)
    {
        if (satOut[i].value == maxU64)
        {
            sawSaturated = true;
        }
    }
    return sawSaturated && pipelinePassed(runFullPipeline(satOut.data(), satCount, 1280., 720.));
}

bool verify500CoincidentAnchors()
{
    std::vector<HudDamageEntry> coincident;
    coincident.reserve(500);
    std::uint64_t expectedSum = 0;
    for (std::uint32_t i = 0; i < 500; ++i)
    {
        const std::uint32_t style = (i < 64) ? 16u : (i % 5u);
        const std::uint64_t dmg = 77u + i;
        expectedSum += dmg;
        coincident.push_back(makeEntry(9000u + i, style, 0.05, 640., 360., dmg));
    }
    std::array<HudDamageEntry, limit> outA{};
    std::array<HudDamageEntry, limit> outB{};
    std::size_t countA = 0;
    std::size_t countB = 0;
    if (!compactLabelsForGrid(coincident.data(), coincident.size(), outA.data(), countA)
        || !compactLabelsForGrid(coincident.data(), coincident.size(), outB.data(), countB)
        || countA != limit || countB != limit
        || std::memcmp(outA.data(), outB.data(), sizeof(outA)) != 0)
    {
        return false;
    }
    std::uint64_t actualSum = 0;
    for (std::size_t i = 0; i < countA; ++i)
    {
        actualSum += outA[i].value;
    }
    return actualSum == expectedSum && pipelinePassed(runFullPipeline(outA.data(), countA, 1280., 720.));
}
bool verifyQuadWidths(const KpuHudLabel &label, std::uint64_t value, std::uint8_t wantLen, double wantWidth) {
    Text text{};
    text.format(value, (label.style & 8u) != 0u);
    std::array<KpuHudSprite, 21> quads{};
    text.quads(label, quads.data());
    if (text.length != wantLen) { return false; }
    for (int q = 0; q < text.length; ++q) {
        const double w = quads[q].rect[2] - quads[q].rect[0];
        if (!(w >= 8.0) || std::abs(w - wantWidth) > 1e-6) { return false; }
    }
    return true;
}

bool verify500OverflowWidthExpansion() {
    std::array<HudDamageEntry, 500> input{};
    for (std::uint32_t i = 0; i < 500u; ++i) {
        const bool isSurvivor = i < 64u;
        const double ax = (i == 0u || !isSurvivor) ? 300. : 900.;
        const double ay = (i == 0u || !isSurvivor) ? 200. : 500.;
        const double age = isSurvivor ? 0.01 : 0.20;
        const std::uint64_t dmg = isSurvivor ? 9u : 9999u;
        input[i] = makeEntry(20000u + i, 0u, age, ax, ay, dmg);
        input[i].label.size[0] = isSurvivor ? 17. : 68.;
        input[i].label.placed = isSurvivor ? 1u : 0u;
        input[i].label.center[0] = ax;
        input[i].label.center[1] = ay;
    }
    std::array<HudDamageEntry, limit> out{};
    std::size_t outCount = 0;
    if (!compactLabelsForGrid(input.data(), input.size(), out.data(), outCount) || outCount != limit) { return false; }
    std::size_t target = limit;
    std::array<KpuHudLabel, limit> labels{};
    for (std::size_t i = 0; i < outCount; ++i) {
        labels[i] = out[i].label;
        if (out[i].label.serial == 20000u) { target = i; }
        else if (std::abs(out[i].label.size[0] - 17.) > 1e-9 || out[i].label.placed != 1u) { return false; }
    }
    if (target >= outCount || out[target].value != 4359573u
        || std::abs(out[target].label.size[0] - 119.) > 1e-9 || out[target].label.placed != 0u) { return false; }
    return runHudRelax(labels.data(), outCount, 1280., 720.) == 1
        && verifyQuadWidths(labels[target], out[target].value, 7u, 17.0)
        && pipelinePassed(runFullPipeline(out.data(), outCount, 1280., 720.));
}
} // namespace

int main() {
    struct Case { const char *name; bool (*fn)(); };
    constexpr Case cases[] = {
        {"filtering and edge cases", verifyFilteringAndEdgeCases},
        {"64 full load passthrough", verifyFullLoad64Passthrough},
        {"66 concurrent duel overflow", verifyDuel66Overflow},
        {"500 concurrent random stress", verify500RandomStress},
        {"500 UINT64_MAX saturation", verify500Saturation},
        {"500 coincident anchors", verify500CoincidentAnchors},
        {"500 overflow width expansion", verify500OverflowWidthExpansion},
    };
    for (std::size_t i = 0; i < sizeof(cases) / sizeof(cases[0]); ++i) {
        if (!cases[i].fn()) { std::printf("FAIL: %s\n", cases[i].name); return static_cast<int>(i + 1); }
    }
    std::puts("PASS: l168 HUD overflow guard verified (filter, 64 passthrough, 66 duel, 500 stress, UINT64_MAX saturation, coincident anchors, width expansion)");
    return 0;
}
