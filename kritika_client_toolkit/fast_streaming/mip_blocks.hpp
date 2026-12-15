// 【模块职责】以固定选择器的二元最小二乘反复优化调色板，分别生成 BC1、BC2 和 BC3 透明度数据。
// 【上游入口与下游输出】离线纹理工具传入 16 像素和 DXT 版本；输出标准小端 8 或 16 字节块和拟合统计。
// 【线程模型与不变量】不提升预定误差；BC3 比较八阶和含绝对 0/255 的六阶码本，BC2 保留逐点透明度。
// 【安全修改指南（供人类与轻量 AI 阅读）】更改端点前先检查 DXT1 透明和退化矩阵，用 test_zenith_mips.py 与独立解码器交叉比对。

#pragma once
#include "mip_fit.hpp"

namespace zenith::mips {
using Bits = std::uint64_t;
using Bytes = std::vector<Byte>;
using Ladder = std::array<int, 8>;

struct Normal {
    double aa = 0;
    double ab = 0;
    double bb = 0;
    Rgb first{};
    Rgb last{};
};

struct Alpha {
    Bits bits = 0;
    unsigned loss = 0;
};

inline Word unpackEndpoint(Rgb left, double a, Rgb right, double b, double determinant) {
    Pixel result{};
    for (int c = 0; c < 3; ++c) {
        double value = (left[c] * a - right[c] * b) / determinant;
        result[c] = Byte(std::lround(std::clamp(value, 0.0, 255.0)));
    }
    return quantize(result);
}

// 最小化加权色值残差；alpha² 是量纲一的可见度权重，最终接受以线性光评价为准。
inline Normal equations(const Block& block, Fit previous, bool cutout) {
    std::array<double, 4> lutWeight{1.0, 0.0, 2.0 / 3.0, 1.0 / 3.0};
    if (cutout) {
        lutWeight[2] = 0.5;
    }
    Normal normal{};
    for (unsigned i = 0; i < block.size(); ++i) {
        const unsigned code = (previous.indices >> (2 * i)) & 3u;
        if (cutout && code == 3) {
            continue;
        }
        const double a = lutWeight[code];
        const double b = 1.0 - a;
        const double weight = double(block[i][3]) * block[i][3];
        normal.aa += a * a * weight;
        normal.ab += a * b * weight;
        normal.bb += b * b * weight;
        plus(normal.first, rgb(block[i]), a * weight);
        plus(normal.last, rgb(block[i]), b * weight);
    }
    return normal;
}

inline Fit improve(const Block& block, bool cutout, Fit fit) {
    for (int round = 0; round < 6; ++round) {
        const auto n = equations(block, fit, cutout);
        const double determinant = n.aa * n.bb - n.ab * n.ab;
        if (determinant <= 1e-11 * n.aa * n.bb) {
            break;
        }
        Word first = unpackEndpoint(n.first, n.bb, n.last, n.ab, determinant);
        Word last = unpackEndpoint(n.last, n.aa, n.first, n.ab, determinant);
        Fit candidate = evaluate(block, {first, last}, cutout);
        if (candidate.loss >= fit.loss) {
            break;
        }
        fit = candidate;
    }
    return fit;
}

inline Ladder alphaTable(int first, int second) {
    Ladder result{first, second, 0, 0, 0, 0, 0, 255};
    int steps = 7;
    if (first <= second) {
        steps = 5;
    }
    for (int i = 1; i < steps; ++i) {
        result[i + 1] = ((steps - i) * first + i * second) / steps;
    }
    return result;
}

inline Alpha quantizedAlpha(const Block& block, int first, int second) {
    const auto palette = alphaTable(first, second);
    Alpha result{Bits(first + 256 * second), 0};
    for (unsigned i = 0; i < block.size(); ++i) {
        int minimum = 256;
        unsigned channel = 0;
        for (unsigned j = 0; j < palette.size(); ++j) {
            const int delta = std::abs(palette[j] - block[i][3]);
            if (delta < minimum) {
                minimum = delta;
                channel = j;
            }
        }
        result.bits |= Bits(channel) << (16 + 3 * i);
        result.loss += unsigned(minimum * minimum);
    }
    return result;
}

inline Bits smoothAlpha(const Block& block) {
    int lower = 255;
    int upper = 0;
    int innerLeft = 255;
    int innerRight = 0;
    for (const auto& p : block) {
        const int alpha = p[3];
        lower = std::min(alpha, lower);
        upper = std::max(alpha, upper);
        if (alpha != 0 && alpha != 255) {
            innerLeft = std::min(alpha, innerLeft);
            innerRight = std::max(alpha, innerRight);
        }
    }
    auto best = quantizedAlpha(block, upper, lower);
    if (best.loss && innerLeft <= innerRight) {
        auto alternative = quantizedAlpha(block, innerLeft, innerRight);
        if (alternative.loss < best.loss) {
            best = alternative;
        }
    }
    return best.bits;
}

inline Bits explicitAlpha(const Block& block) {
    Bits value = 0;
    for (unsigned i = 0; i < block.size(); ++i) {
        value |= Bits((int(block[i][3]) + 8) / 17) << (i * 4);
    }
    return value;
}

inline void append(Bytes& stream, Bits data) {
    for (int i = 0; i < 8; ++i) {
        stream.push_back(Byte(data >> (8 * i)));
    }
}

inline void compress(Bytes& stream, const Block& block, int format) {
    bool cutout = false;
    if (format == 1) {
        cutout = std::any_of(block.begin(), block.end(), [](Pixel p) {
            return p[3] < 128;
        });
    } else if (format == 3) {
        append(stream, explicitAlpha(block));
    } else {
        append(stream, smoothAlpha(block));
    }
    const Fit initial = extremes(block, cutout);
    const Fit fit = improve(block, cutout, initial);
    const Bits endpoints = fit.colors.first | (Bits(fit.colors.second) << 16);
    append(stream, endpoints | (Bits(fit.indices) << 32));
}
}  // namespace zenith::mips
