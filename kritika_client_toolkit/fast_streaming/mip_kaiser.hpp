// 【模块职责】为明确标记为 sRGB 的颜色图构建 β=6.5 的分离式 Kaiser 低通核与预乘透明度金字塔。
// 【上游入口与下游输出】离线编译器送入 RGBA8；返回线性预乘浮点层和独立输出的 sRGB8 颜色，保留原始首层。
// 【线程模型与不变量】工作线程只读前一级；按像素中心采样、边界钳位，RGB 不超过覆盖率，绝不将法线或数据当颜色。
// 【安全修改指南（供人类与轻量 AI 阅读）】改半径、相位或边界时运行 test_zenith_mips.py 对比双精度参考和透明边缘，再做非方形回归。

#pragma once
#include <algorithm>
#include <array>
#include <cmath>
#include <cstdint>
#include <vector>

namespace zenith::mips {
using Byte = std::uint8_t;
using Pixel = std::array<Byte, 4>;
using Light = std::array<float, 4>;
using Surface = std::vector<Light>;

struct Axis {
    int used = 0;
    std::array<int, 26> indices{};
    std::array<float, 26> weights{};
};

constexpr double beta = 6.5;
constexpr double lobes = 4.0;
constexpr double pi = 3.14159265358979323846;

// I₀(x) 量纲一。参数限 [0,6.5]，正项级数，终止误差低于 double 舍入。
inline double bessel(double x) {
    double sum = 1.0;
    double term = 1.0;
    for (int k = 1; k <= 32; ++k) {
        term *= x * x / (4.0 * k * k);
        sum += term;
        if (term < 1e-18 * sum) {
            break;
        }
    }
    return sum;
}

inline double kernel(double distance) {
    if (std::abs(distance) >= lobes) {
        return 0;
    }
    if (distance == 0.0) {
        return 1;
    }
    const double phase = distance * pi;
    const double radius = distance / lobes;
    const double window = bessel(beta * std::sqrt(1 - radius * radius)) / bessel(beta);
    return std::sin(phase) / phase * window;
}

// 相位与宽度以输入像素为单位，奇数尾部按整图视场面积重采样，不丢边。
inline std::vector<Axis> filter(int source) {
    const int count = std::max(source / 2, 1);
    const double scale = double(source) / count;
    std::vector<Axis> table(count);
    for (int i = 0; i < count; ++i) {
        Axis& taps = table[i];
        const double center = (i + 0.5) * scale - 0.5;
        const int left = int(std::ceil(center - scale * lobes));
        const int right = int(std::floor(center + scale * lobes));
        double sum = 0.0;
        for (int j = left; j <= right; ++j) {
            const double weight = kernel((j - center) / scale);
            taps.indices.at(taps.used) = std::clamp(j, 0, source - 1);
            taps.weights.at(taps.used) = float(weight);
            ++taps.used;
            sum += weight;
        }
        for (int k = 0; k < taps.used; ++k) {
            taps.weights[k] = float(taps.weights[k] / sum);
        }
    }
    return table;
}

// sRGB transfer：输入和输出均为量纲一，不对 alpha 应用传递函数。
inline float linear(Byte component) {
    const double v = component / 255.0;
    if (v <= 0.04045) {
        return float(v / 12.92);
    }
    return float(std::pow((v + 0.055) / 1.055, 2.4));
}

inline const auto& lut() {
    static const auto values = [] {
        std::array<float, 256> data{};
        for (unsigned i = 0; i < data.size(); ++i) {
            data[i] = linear(Byte(i));
        }
        return data;
    }();
    return values;
}

inline Byte encode(float light) {
    if (light <= 0.0031308f) {
        return Byte(std::lround(light * 12.92 * 255));
    }
    return Byte(std::lround((1.055 * std::pow(light, 1.0 / 2.4) - 0.055) * 255));
}

inline Light associate(Pixel p) {
    const auto& curve = lut();
    const float alpha = p[3] / 255.0f;
    return {curve[p[0]] * alpha, curve[p[1]] * alpha, curve[p[2]] * alpha, alpha};
}

inline Pixel exportColor(const Light& p) {
    if (p[3] <= 1e-12f) {
        return {};
    }
    return {encode(p[0] / p[3]), encode(p[1] / p[3]), encode(p[2] / p[3]), Byte(std::lround(p[3] * 255))};
}

inline Light sample(const Light* data, const Axis& taps, int step) {
    Light sum{};
    for (int i = 0; i < taps.used; ++i) {
        const Light& color = data[taps.indices[i] * step];
        const float weight = taps.weights[i];
        for (unsigned c = 0; c < sum.size(); ++c) {
            sum[c] += color[c] * weight;
        }
    }
    return sum;
}

inline Light bounded(Light value) {
    value[3] = std::clamp(value[3], 0.0f, 1.0f);
    for (int i = 0; i < 3; ++i) {
        value[i] = std::clamp(value[i], 0.0f, value[3]);
    }
    return value;
}

inline Surface reduce(const Surface& source, int width, int height) {
    const auto columns = filter(width);
    const auto rows = filter(height);
    const int stride = int(columns.size());
    Surface horizontal(stride * height);
    for (int y = 0; y < height; ++y) {
        const Light* row = source.data() + y * width;
        for (int x = 0; x < stride; ++x) {
            horizontal[y * stride + x] = sample(row, columns[x], 1);
        }
    }
    Surface reduced(stride * rows.size());
    for (int y = 0; y < int(rows.size()); ++y) {
        for (int x = 0; x < stride; ++x) {
            const auto color = sample(horizontal.data() + x, rows[y], stride);
            reduced[y * stride + x] = bounded(color);
        }
    }
    return reduced;
}
}  // namespace zenith::mips
