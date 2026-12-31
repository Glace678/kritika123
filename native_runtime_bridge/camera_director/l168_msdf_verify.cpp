// 【模块职责】验证 MSDF 图集半纹素 UV 内缩、小字号接缝零跨格渗色与描边无硬裁切。
// 【上游入口与下游输出】直接调用 caption_atlas.hpp 烘焙 352×48 RGB8 图集并模拟 HLSL 双线性采样输出。
// 【线程模型与不变量】纯内存只读校验；不改动纹理尺寸契约，验证 shape >= interior 预乘 Alpha 不变量。
// 【安全修改指南（供人类与轻量 AI 阅读）】g++ -std=c++20 -O2 -Wall -Wextra -Werror l168_msdf_verify.cpp -o /tmp/l168_msdf_verify && /tmp/l168_msdf_verify。
#include "caption_atlas.hpp"
#include <algorithm>
#include <array>
#include <cmath>
#include <cstdint>
#include <cstdio>
#include <vector>

namespace
{
constexpr int atlasWidth = zenith::overlay::width * zenith::overlay::glyphs;
constexpr int atlasHeight = zenith::overlay::height;
constexpr double footprintMin = 0.001;
constexpr double footprintMax = 2.5;
constexpr double outlineBias = 1.4;

double saturate(double value)
{
    return std::clamp(value, 0., 1.);
}

double median3(double a, double b, double c)
{
    return std::max(std::min(a, b), std::min(std::max(a, b), c));
}

double sampleSignedDistance(const std::vector<std::uint8_t> &rgb, double u, double v)
{
    const double x = u * atlasWidth - 0.5;
    const double y = v * atlasHeight - 0.5;
    const int ix = static_cast<int>(std::floor(x));
    const int iy = static_cast<int>(std::floor(y));
    const double tx = x - ix;
    const double ty = y - iy;
    const int x0 = std::clamp(ix, 0, atlasWidth - 1);
    const int x1 = std::clamp(ix + 1, 0, atlasWidth - 1);
    const int y0 = std::clamp(iy, 0, atlasHeight - 1);
    const int y1 = std::clamp(iy + 1, 0, atlasHeight - 1);
    double channel[3]{};
    for (int c = 0; c < 3; ++c)
    {
        const double p00 = rgb[(y0 * atlasWidth + x0) * 3 + c] / 255.;
        const double p10 = rgb[(y0 * atlasWidth + x1) * 3 + c] / 255.;
        const double p01 = rgb[(y1 * atlasWidth + x0) * 3 + c] / 255.;
        const double p11 = rgb[(y1 * atlasWidth + x1) * 3 + c] / 255.;
        const double top = p00 * (1. - tx) + p10 * tx;
        const double bottom = p01 * (1. - tx) + p11 * tx;
        channel[c] = top * (1. - ty) + bottom * ty;
    }
    return (median3(channel[0], channel[1], channel[2]) - 0.5) * 8.;
}

struct ShadeSample
{
    double signedDistance;
    double footprint;
    double interior;
    double shape;
};

ShadeSample evaluatePixel(const std::vector<std::uint8_t> &rgb, double u, double v, double du, double dv)
{
    const double d = sampleSignedDistance(rgb, u, v);
    const double ddx = std::abs(sampleSignedDistance(rgb, u + 0.5 * du, v) -
                                sampleSignedDistance(rgb, u - 0.5 * du, v));
    const double ddy = std::abs(sampleSignedDistance(rgb, u, v + 0.5 * dv) -
                                sampleSignedDistance(rgb, u, v - 0.5 * dv));
    const double footprint = std::clamp(ddx + ddy, footprintMin, footprintMax);
    const double interior = saturate(0.5 + d / footprint);
    const double shape = saturate(0.5 + (d + outlineBias) / footprint);
    return {d, footprint, interior, shape};
}

KpuHudSprite buildSingleGlyphSprite(int glyphId, double pixelWidth, double pixelHeight)
{
    KpuHudLabel label{};
    label.center[0] = pixelWidth * 0.5;
    label.center[1] = pixelHeight * 0.5;
    label.size[0] = pixelWidth;
    label.size[1] = pixelHeight;
    label.scale = 1.;
    label.serial = static_cast<std::uint32_t>(glyphId + 1);
    zenith::overlay::Text text{};
    text.digits[0] = static_cast<std::uint8_t>(glyphId);
    text.length = 1;
    KpuHudSprite sprite{};
    text.quads(label, &sprite);
    return sprite;
}

bool verifyUvInsetContract()
{
    for (int id = 0; id < zenith::overlay::glyphs; ++id)
    {
        const KpuHudSprite sprite = buildSingleGlyphSprite(id, 16., 24.);
        const double expectedU0 = (id * zenith::overlay::width + 0.5) / double(atlasWidth);
        const double expectedU1 = ((id + 1) * zenith::overlay::width - 0.5) / double(atlasWidth);
        if (sprite.uv[0] != expectedU0 || sprite.uv[2] != expectedU1 || sprite.uv[1] != 0. || sprite.uv[3] != 1.)
        {
            std::fprintf(stderr, "FAIL uv contract glyph=%d got=[%.17g, %.17g]\n", id, sprite.uv[0], sprite.uv[2]);
            return false;
        }
    }
    return true;
}

bool verifySeamZeroBleed(const std::vector<std::uint8_t> &rgb, int glyphId, int widthPx)
{
    const int heightPx = std::max(6, (widthPx * atlasHeight) / zenith::overlay::width);
    const KpuHudSprite sprite = buildSingleGlyphSprite(glyphId, widthPx, heightPx);
    const double du = (sprite.uv[2] - sprite.uv[0]) / widthPx;
    const double dv = (sprite.uv[3] - sprite.uv[1]) / heightPx;
    for (int row = 0; row < heightPx; ++row)
    {
        const double v = sprite.uv[1] + (row + 0.5) * dv;
        const ShadeSample leftEdge = evaluatePixel(rgb, sprite.uv[0], v, du, dv);
        const ShadeSample rightEdge = evaluatePixel(rgb, sprite.uv[2], v, du, dv);
        if (leftEdge.shape != 0. || rightEdge.shape != 0.)
        {
            std::fprintf(stderr, "FAIL seam bleed glyph=%d width=%d row=%d left=%.6f right=%.6f\n",
                         glyphId, widthPx, row, leftEdge.shape, rightEdge.shape);
            return false;
        }
    }
    return true;
}

bool verifySmallWidthNoHardClip(const std::vector<std::uint8_t> &rgb, int glyphId, int widthPx)
{
    const int heightPx = (widthPx * atlasHeight) / zenith::overlay::width;
    const KpuHudSprite sprite = buildSingleGlyphSprite(glyphId, widthPx, heightPx);
    const double du = (sprite.uv[2] - sprite.uv[0]) / widthPx;
    const double dv = (sprite.uv[3] - sprite.uv[1]) / heightPx;
    double maxInterior = 0.;
    for (int row = 0; row < heightPx; ++row)
    {
        const double v = sprite.uv[1] + (row + 0.5) * dv;
        const ShadeSample rightBoundary = evaluatePixel(rgb, sprite.uv[2], v, du, dv);
        if (rightBoundary.shape != 0. || rightBoundary.signedDistance > -3.2)
        {
            std::fprintf(stderr, "FAIL hard clip glyph=%d width=%d row=%d sd=%.4f shape=%.6f\n",
                         glyphId, widthPx, row, rightBoundary.signedDistance, rightBoundary.shape);
            return false;
        }
        for (int col = 0; col < widthPx; ++col)
        {
            const double u = sprite.uv[0] + (col + 0.5) * du;
            const ShadeSample sample = evaluatePixel(rgb, u, v, du, dv);
            if (sample.shape < sample.interior)
            {
                std::fprintf(stderr, "FAIL premult invariant glyph=%d width=%d (%d,%d)\n", glyphId, widthPx, col, row);
                return false;
            }
            maxInterior = std::max(maxInterior, sample.interior);
        }
    }
    if (maxInterior < 0.99)
    {
        std::fprintf(stderr, "FAIL missing glyph interior glyph=%d width=%d maxInterior=%.4f\n",
                     glyphId, widthPx, maxInterior);
        return false;
    }
    return true;
}
} // namespace

int main()
{
    static_assert(zenith::overlay::textureBytes == 50688, "kpu_hud_atlas byte contract changed");
    if (!verifyUvInsetContract())
    {
        return 1;
    }
    std::vector<std::uint8_t> rgb(zenith::overlay::textureBytes, 0);
    zenith::overlay::bake(rgb.data());
    for (int widthPx = 4; widthPx <= 32; ++widthPx)
    {
        for (int glyphId = 0; glyphId < zenith::overlay::glyphs; ++glyphId)
        {
            if (!verifySeamZeroBleed(rgb, glyphId, widthPx))
            {
                return 2;
            }
            if (widthPx >= 12 && widthPx <= 20 && !verifySmallWidthNoHardClip(rgb, glyphId, widthPx))
            {
                return 3;
            }
        }
    }
    std::puts("l168_msdf_verify: PASS (4..32 px seam shape==0.0, 12..20 px no hard clip, 50688 bytes intact)");
    return 0;
}
