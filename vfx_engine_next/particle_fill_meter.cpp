// 【模块职责】提供粒子填充的离线参考光栅与覆盖度测量。
// 【上游入口与下游输出】由 curl_trails.py 的 --raster 路径传入粒子夹具并回报软件统计。
// 【线程模型与不变量】不接图形驱动或游戏进程；保持边界裁剪与累计口径。
// 【安全修改指南（供人类与轻量 AI 阅读）】改光栅规则须对照 curl_trails.py 的合成输入，不冒称 GPU 填充率。
// Offline reference renderer for curl_trails.py --raster. Not a driver or game-process measurement.
#include <algorithm>
#include <array>
#include <bit>
#include <cmath>
#include <cstdint>
#include <cstdio>
#include <fstream>
#include <iostream>
#include <stdexcept>
#include <string>
#include <vector>
#ifdef _WIN32
#include <fcntl.h>
#include <io.h>
#endif

namespace
{
constexpr int W = 1920, H = 1080;
using Color = std::array<float, 3>;
struct Point
{
    float x, y, z;
};
static_assert(sizeof(Point) == 12 && std::endian::native == std::endian::little);
constexpr Color slate{.026f, .044f, .077f};
constexpr Color palette[] = {{.035f, .40f, 1}, {.15f, .94f, .82f}, {.58f, .18f, 1}, {1, .22f, .04f}};
struct Meter
{
    std::array<std::uint64_t, 4> pixels{};
    std::uint64_t sum = 0;
    void add(int kind, int n)
    {
        pixels[kind] += n;
        sum += n;
    }
};
struct Quad
{
    float x, y, r;
    int left, top, right, bottom;
    int pixels() const
    {
        return std::max(0, right - left) * std::max(0, bottom - top);
    }
};
unsigned stable(unsigned i)
{
    i ^= i >> 16;
    i *= 0x7feb352d;
    i ^= i >> 15;
    i *= 0x846ca68b;
    return i ^ (i >> 16);
}
struct ParticleStyle
{
    int kind;
    unsigned key;
    float radius;
};

std::vector<ParticleStyle> particleStyles(unsigned count)
{
    std::vector<ParticleStyle> styles;
    styles.reserve(count);
    for (unsigned i = 0; i < count; ++i)
    {
        styles.push_back({int(i % 4), stable(i + 73) % 10000, 5.f + float(stable(i + 69081) % 17)});
    }
    return styles;
}

Quad project(Point p, const ParticleStyle &style, float cosine, float sine)
{
    const int kind = style.kind;
    float u = p.x * cosine + p.y * sine;
    float v = p.y * cosine - p.x * sine;
    float scale = 1.f / (1.28f + .18f * v);
    float x = (kind + .5f) * 480.f + 233.f * u * scale;
    float y = 532.f - (p.z + .08f * v) * 335.f * scale;
    float r = style.radius * scale;
    return {x,
            y,
            r,
            std::max(int(std::floor(x - r)), kind * 480 + 6),
            std::max(int(std::floor(y - r)), 147),
            std::min(int(std::ceil(x + r)), kind * 480 + 474),
            std::min(int(std::ceil(y + r)), 904)};
}
std::vector<Color> backdrop()
{
    std::vector<Color> img(W * H);
    for (int y = 0; y < H; y++)
    {
        for (int x = 0; x < W; x++)
        {
            float u = (x % 480 - 240) / 239.f, v = (y - 530) / 470.f;
            float glow = .115f * std::exp(-3 * u * u - 2 * v * v);
            float line =
                ((x % 480 == 0 && x > 0 && y >= 175 && y < 880) || y == 139 || y == 923) ? .138f : 0;
            for (int k = 0; k < 3; k++)
            {
                img[y * W + x][k] = slate[k] + line + glow * palette[x / 480][k];
            }
        }
    }

    return img;
}
void deposit(std::vector<float> &field, Quad q)
{
    float inv = 1 / (q.r * q.r);
    for (int y = q.top; y < q.bottom; y++)
    {
        float sy = y + .5f - q.y;
        for (int x = q.left; x < q.right; x++)
        {
            float sx = x + .5f - q.x;
            float d2 = (sx * sx + sy * sy) * inv;
            float w = std::max(0.f, 1 - d2);
            float core = std::max(0.f, 1 - 31 * d2);
            field[y * W + x] += .009f * w * w * w + .63f * core * core;
        }
    }
}
void display(const std::vector<float> &field, const std::vector<Color> &bg,
             std::vector<std::uint8_t> &rgb)
{
    for (int i = 0; i < W * H; i++)
    {
        float e = field[i];
        const Color &c = palette[i % W / 480];
        for (int channel = 0; channel < 3; channel++)
        {
            float energy = (1.15f * e) * (c[channel] + .11f * e);
            float v = bg[i][channel] + energy / (1.f + energy);
            rgb[3 * i + channel] = std::uint8_t(std::min(255.f, 255.f * v));
        }
    }
    if (std::fwrite(rgb.data(), 1, rgb.size(), stdout) != rgb.size())
    {
        throw std::runtime_error("output");
    }
}
void framePass(const std::vector<Point> &cloud, const std::vector<ParticleStyle> &styles,
               unsigned frame, std::vector<float> &field, std::array<Meter, 3> &measurements)
{
    const float angle = .55f * std::sin(.024f * frame);
    const float cosine = std::cos(angle);
    const float sine = std::sin(angle);
    for (unsigned i = 0; i < cloud.size(); ++i)
    {
        const auto p = cloud[i];
        if (!(std::abs(p.x) < 3 && std::abs(p.y) < 3 && std::abs(p.z) < 3))
        {
            throw std::runtime_error("coordinate");
        }
        const auto &style = styles[i];
        const auto q = project(p, style, cosine, sine);
        const int pixels = q.pixels();
        measurements[0].add(style.kind, pixels);
        if (style.key < 2950)
        {
            measurements[1].add(style.kind, pixels);
        }
        if (style.key < 1750)
        {
            measurements[2].add(style.kind, pixels);
        }
        if (!field.empty())
        {
            deposit(field, q);
        }
    }
}

std::array<double, 3> reductions(const std::array<Meter, 3> &m)
{
    if (m[0].sum == 0)
    {
        throw std::runtime_error("no visible reference coverage");
    }
    std::array<double, 3> savings{};
    for (int index = 0; index < 3; ++index)
    {
        savings[index] = 1. - double(m[index].sum) / m[0].sum;
    }
    if (savings[1] < .65 || savings[2] < .80)
    {
        throw std::runtime_error("fill budget");
    }
    return savings;
}

void binaryVideoOutput()
{
#ifdef _WIN32
    if (_setmode(_fileno(stdout), _O_BINARY) == -1)
    {
        throw std::runtime_error("binary RGB output");
    }
#endif
}

void report(const std::array<Meter, 3> &m, unsigned frames, unsigned points, const std::string &path)
{
    const auto savings = reductions(m);
    std::ofstream out(path);
    out << "{\n  \"metric\":\"clipped CPU ambient quads, including overlaps; not measured GPU throughput\","
        << "\n  \"resolution\":[1920,1080],\"frames\":" << frames << ",\"particles\":" << points
        << ",\"passes\":[";
    for (int n = 0; n < 3; n++)
    {
        if (n)
        {
            out << ",";
        }

        out << "\n    {\"name\":\"" << std::array{"reference", "legacy", "potato"}[n]
            << "\",\"writes\":" << m[n].sum << ",\"components\":[";
        for (int k = 0; k < 4; k++)
        {
            if (k)
            {
                out << ",";
            }

            out << m[n].pixels[k];
        }
        out << "],\"reduction\":" << savings[n] << "}";
    }
    out << "\n  ]\n}\n";
    if (!out)
    {
        throw std::runtime_error("report");
    }
}
} // namespace
int main(int argc, char **argv)
try
{
    if (argc != 3 && argc != 4)
    {
        throw std::runtime_error("positions.xyz32 report.json [--rgb]");
    }

    bool video = argc == 4 && std::string(argv[3]) == "--rgb";
    if (argc == 4 && !video)
    {
        throw std::runtime_error("unknown output");
    }

    std::ifstream in(argv[1], std::ios::binary);
    std::uint32_t n{}, frames{};
    in.read(reinterpret_cast<char *>(&n), 4);
    in.read(reinterpret_cast<char *>(&frames), 4);
    if (n != 10666 || !frames || frames > 1860)
    {
        throw std::runtime_error("shape");
    }

    std::vector<Color> bg;
    std::vector<float> field;
    std::vector<std::uint8_t> rgb;
    if (video)
    {
        binaryVideoOutput();
        bg = backdrop();
        field.resize(W * H);
        rgb.resize(W * H * 3);
    }
    std::vector<Point> cloud(n);
    const auto styles = particleStyles(n);
    std::array<Meter, 3> measurements{};
    for (unsigned f = 0; f < frames; f++)
    {
        if (!in.read(reinterpret_cast<char *>(cloud.data()), sizeof(Point) * n))
        {
            throw std::runtime_error("frame");
        }

        if (video)
        {
            std::fill(field.begin(), field.end(), 0);
        }

        framePass(cloud, styles, f, field, measurements);
        if (video)
        {
            display(field, bg, rgb);
        }
    }
    if (in.peek() != EOF)
    {
        throw std::runtime_error("tail");
    }

    report(measurements, frames, n, argv[2]);
    return 0;
}
catch (const std::exception &e)
{
    std::cerr << e.what() << "\n";
    return 1;
}
