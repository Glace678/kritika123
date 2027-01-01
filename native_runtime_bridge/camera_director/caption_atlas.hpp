// 【模块职责】定义自有斜切七段数字、闪电角标的几何轮廓和多通道距离场，生成宿主可绘制的细分矩形。
// 【上游入口与下游输出】初始化时写入 RGB8 字图；运行时将物理桥布局结果与无符号数值展开为图元。
// 【线程模型与不变量】字形独立生成，不读取外部字体；所有矩形位于最终排版包围盒之内。
// 【安全修改指南（供人类与轻量 AI 阅读）】改边距、单元大小或距离范围时，必须同步着色器和独立中心像素测试。
#pragma once
#include "coulomb_damage_hud.hpp"

namespace zenith::overlay
{
constexpr int width = 32;
constexpr int height = 48;
constexpr int glyphs = 11;
constexpr int textureBytes = width * glyphs * height * 3;

struct Segment
{
    struct Edge
    {
        Point start;
        Point direction;
        double lengthSquared;
    };
    std::array<Edge, 6> edges;

    Segment(Point a, Point b)
    {
        const Point delta = b - a;
        const Point along = delta * (2.2 / std::sqrt(delta.norm2()));
        const Point side{-along.y, along.x};
        const Point outline[]{
            a, a + along - side, b - along - side, b, b - along + side, a + along + side, a,
        };
        for (std::size_t edge = 0; edge < edges.size(); ++edge)
        {
            const Point direction = outline[edge + 1] - outline[edge];
            edges[edge] = {outline[edge], direction, direction.norm2()};
        }
    }

    void evaluate(Point p, double *distance) const
    {
        double square[]{64., 64., 64.};
        bool inside = true;
        for (int edge = 0; edge < 6; ++edge)
        {
            const Edge &line = edges[edge];
            const Point local = p - line.start;
            const Point direction = line.direction;
            const double dot = local.x * direction.x + local.y * direction.y;
            const double parameter = std::clamp(dot / line.lengthSquared, 0., 1.);
            const double gap = (local - direction * parameter).norm2();
            // 相邻边分别分配青、品红、黄；每条边对两路距离有贡献，保留斜切棱角。
            const int first = (edge + 1) % 3;
            const int second = (edge + 2) % 3;
            square[first] = std::min(square[first], gap);
            square[second] = std::min(square[second], gap);
            inside &= direction.x * local.y >= direction.y * local.x;
        }
        for (int channel = 0; channel < 3; ++channel)
        {
            const double d = std::sqrt(square[channel]);
            distance[channel] = std::max(distance[channel], inside ? d : -d);
        }
    }
};

using SegmentDistances = std::array<std::array<double, 3>, 10>;

inline SegmentDistances segmentDistances(Point p)
{
    // The slanted outline is fixed for every pixel of the first-party atlas.
    static const Segment segments[]{
        {{6., 5.}, {26., 5.}}, {{26., 6.}, {26., 23.}}, {{26., 25.}, {26., 42.}},
        {{6., 43.}, {26., 43.}}, {{6., 25.}, {6., 42.}}, {{6., 6.}, {6., 23.}},
        {{6., 24.}, {26., 24.}}, {{23., 4.}, {8., 24.}}, {{7., 24.}, {25., 24.}},
        {{24., 24.}, {9., 44.}},
    };
    SegmentDistances result;
    for (int id = 0; id < 10; ++id)
    {
        result[id] = {-8., -8., -8.};
        segments[id].evaluate(p, result[id].data());
    }
    return result;
}

inline void writeGlyphPixel(int glyph, const SegmentDistances &segments, std::uint8_t *rgb)
{
    constexpr unsigned masks[]{63, 6, 91, 79, 102, 109, 125, 7, 127, 111, 896};
    double distance[]{-8., -8., -8.};
    for (int id = 0; id < 10; ++id)
    {
        if ((masks[glyph] >> id) & 1)
        {
            for (int channel = 0; channel < 3; ++channel)
            {
                distance[channel] = std::max(distance[channel], segments[id][channel]);
            }
        }
    }
    for (int channel = 0; channel < 3; ++channel)
    {
        const double value = std::clamp(.5 + distance[channel] / 8., 0., 1.);
        rgb[channel] = static_cast<std::uint8_t>(std::round(255. * value));
    }
}

inline void bake(std::uint8_t *rgb)
{
    // Every glyph shares the same authored segment geometry. Evaluate at each local pixel
    // once, then take the former ordered maximum for each glyph's independent segment mask.
    for (int y = 0; y < height; ++y)
    {
        for (int x = 0; x < width; ++x)
        {
            const auto distances = segmentDistances({x + .5, y + .5});
            for (int glyph = 0; glyph < glyphs; ++glyph)
            {
                writeGlyphPixel(glyph, distances, rgb + (y * width * glyphs + glyph * width + x) * 3);
            }
        }
    }
}

// All faces in the first-party atlas share these horizontal texture bounds.
struct GlyphUv {
    double left, right;
};

inline constexpr auto glyphUv = [] {
    std::array<GlyphUv, glyphs> result{};
    for (int id = 0; id < glyphs; ++id) {
        result[id] = {(id * width + .5) / double(width * glyphs),
                      ((id + 1) * width - .5) / double(width * glyphs)};
    }
    return result;
}();

struct Text
{
    // A uint64_t has at most 20 decimal digits, plus a possible badge.
    std::uint8_t digits[21];
    std::uint8_t length = 0;

    void format(std::uint64_t value, bool badge)
    {
        length = 0;
        do
        {
            digits[length++] = static_cast<std::uint8_t>(value % 10);
            value /= 10;
        } while (value);
        if (badge)
        {
            digits[length++] = 10;
        }
    }

    void quads(const KpuHudLabel &label, KpuHudSprite *output) const
    {
        const double span = label.size[0] * label.scale;
        const double half = label.size[1] * label.scale * .5;
        const double start = label.center[0] - span * .5;
        const double step = span / length;
        for (int i = 0; i < length; ++i)
        {
            const auto id = digits[length - 1 - i];
            auto &glyph = output[i];
            glyph.rect[0] = start + step * i;
            glyph.rect[1] = label.center[1] - half;
            // Match the occupied box's exact right edge before the host rounds to whole pixels.
            glyph.rect[2] = i + 1 == length ? label.center[0] + span * .5 : start + step * (i + 1);
            glyph.rect[3] = label.center[1] + half;
            glyph.uv[0] = glyphUv[id].left;
            glyph.uv[1] = 0.;
            glyph.uv[2] = glyphUv[id].right;
            glyph.uv[3] = 1.;
            glyph.top = label.top;
            glyph.bottom = label.bottom;
            glyph.outline = label.outline;
            glyph.glyph = id;
            glyph.serial = label.serial;
        }
    }
};
} // namespace zenith::overlay
