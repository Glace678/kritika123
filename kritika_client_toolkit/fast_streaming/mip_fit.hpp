// 【模块职责】将 4×4 颜色块拟合为 BC1/BC2/BC3 的 RGB565 端点及选择器。
// 【上游入口与下游输出】Kaiser 离线编译器给出 sRGB8；输出颜色码、逐像素索引和与解码后线性颜色的感知误差。
// 【线程模型与不变量】每块局部拟合；比较主轴、包围盒和最小二乘候选，透明 DXT1 的保留索引恒为 3。
// 【安全修改指南（供人类与轻量 AI 阅读）】仅可用误差不增的候选替换当前解；运行 test_zenith_mips.py 核查透明、渐变、单色和边缘块。

#pragma once
#include "mip_kaiser.hpp"
#include <limits>
#include <utility>

namespace zenith::mips {
using Rgb = std::array<double, 3>;
using Block = std::array<Pixel, 16>;
using Palette = std::array<Pixel, 4>;
using Word = std::uint16_t;
using Pair = std::pair<Word, Word>;

struct Fit {
    Pair colors{};
    unsigned indices = 0;
    double loss = std::numeric_limits<double>::infinity();
};

inline Word quantize(Pixel color) {
    int red = (color[0] * 31 + 127) / 255;
    int green = (color[1] * 63 + 127) / 255;
    int blue = (color[2] * 31 + 127) / 255;
    return Word(red << 11 | green << 5 | blue);
}

inline Pixel expand(Word code) {
    int red = code >> 11;
    int green = (code >> 5) & 63;
    int blue = code & 31;
    return {Byte(red << 3 | red >> 2), Byte(green << 2 | green >> 4), Byte(blue << 3 | blue >> 2), 255};
}

inline Pair order(Pair colors, bool cutout) {
    if ((colors.first > colors.second) == cutout) {
        std::swap(colors.first, colors.second);
    }
    if (!cutout && colors.first == colors.second) {
        if (colors.first == 65535) {
            --colors.second;
        } else {
            ++colors.first;
        }
    }
    return colors;
}

inline Palette palette(Pair pair, bool cutout) {
    const Pixel low = expand(pair.first);
    const Pixel high = expand(pair.second);
    Palette colors{low, high, {}, {}};
    for (int i = 0; i < 3; ++i) {
        if (cutout) {
            colors[2][i] = Byte((low[i] + high[i]) / 2);
        } else {
            colors[2][i] = Byte((2 * low[i] + high[i]) / 3);
            colors[3][i] = Byte((low[i] + 2 * high[i]) / 3);
        }
    }
    return colors;
}

// Linear BT.709 coefficients：以可见覆盖率加权的线性 RGB 误差，量纲一。
inline double error(Pixel a, Pixel b) {
    const auto& table = lut();
    double red = table[a[0]] - table[b[0]];
    double green = table[a[1]] - table[b[1]];
    double blue = table[a[2]] - table[b[2]];
    return (0.2126 * red * red + 0.7152 * green * green + 0.0722 * blue * blue) * a[3] * a[3];
}

inline Fit evaluate(const Block& block, Pair raw, bool cutout) {
    Fit fit{order(raw, cutout), 0, 0};
    const auto colors = palette(fit.colors, cutout);
    int active = 4;
    if (cutout) {
        active = 3;
    }
    for (unsigned i = 0; i < block.size(); ++i) {
        if (cutout && block[i][3] < 128) {
            fit.indices |= 3u << (2 * i);
            continue;
        }
        double best = std::numeric_limits<double>::infinity();
        unsigned index = 0;
        for (int j = 0; j < active; ++j) {
            double current = error(block[i], colors[j]);
            if (current < best) {
                best = current;
                index = unsigned(j);
            }
        }
        fit.indices |= index << (2 * i);
        fit.loss += best;
    }
    return fit;
}

inline double dot(Rgb a, Rgb b) {
    return a[0] * b[0] + a[1] * b[1] + a[2] * b[2];
}

inline void plus(Rgb& a, const Rgb& b, double scale) {
    for (unsigned i = 0; i < a.size(); ++i) {
        a[i] += b[i] * scale;
    }
}

inline Rgb rgb(Pixel pixel) {
    return {double(pixel[0]), double(pixel[1]), double(pixel[2])};
}

inline Rgb visibleMean(const Block& block) {
    Rgb mean{};
    double mass = 0;
    for (const auto& pixel : block) {
        plus(mean, rgb(pixel), pixel[3]);
        mass += pixel[3];
    }
    for (double& x : mean) {
        x /= std::max(mass, 1.0);
    }
    return mean;
}

// Power iteration：在色值协方差上取投影主轴。通道单位均为 8 位色值。
inline Rgb principalAxis(const Block& block, Rgb mean) {
    std::array<Rgb, 3> matrix{};
    for (auto point : block) {
        Rgb difference = rgb(point);
        plus(difference, mean, -1.0);
        for (int row = 0; row < 3; ++row) {
            plus(matrix[row], difference, difference[row] * point[3]);
        }
    }
    Rgb direction{0.2126, 0.7152, 0.0722};
    for (int i = 0; i < 5; ++i) {
        Rgb next{dot(matrix[0], direction), dot(matrix[1], direction), dot(matrix[2], direction)};
        const double length = std::sqrt(dot(next, next));
        if (length < 1e-12) {
            break;
        }
        direction = {};
        plus(direction, next, 1.0 / length);
    }
    return direction;
}

inline Fit extremes(const Block& block, bool cutout) {
    const auto axis = principalAxis(block, visibleMean(block));
    Pixel low{255, 255, 255, 0}, high{};
    Pixel first{}, last{};
    double lower = std::numeric_limits<double>::infinity();
    double upper = -lower;
    for (auto pixel : block) {
        if (!pixel[3] || (cutout && pixel[3] < 128)) {
            continue;
        }
        for (int c = 0; c < 3; ++c) {
            low[c] = std::min(low[c], pixel[c]);
            high[c] = std::max(high[c], pixel[c]);
        }
        const double distance = dot(axis, rgb(pixel));
        if (distance < lower) {
            lower = distance;
            first = pixel;
        }
        if (distance > upper) {
            upper = distance;
            last = pixel;
        }
    }
    auto box = evaluate(block, {quantize(low), quantize(high)}, cutout);
    auto projection = evaluate(block, {quantize(first), quantize(last)}, cutout);
    if (projection.loss < box.loss) {
        return projection;
    }
    return box;
}
}  // namespace zenith::mips
