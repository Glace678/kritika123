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
#include <string>
#include <vector>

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
Quad project(Point p, int kind, unsigned id, float angle)
{
    float u = p.x * std::cos(angle) + p.y * std::sin(angle),
          v = p.y * std::cos(angle) - p.x * std::sin(angle);
    float scale = 1.f / (1.28f + .18f * v);
    float x = (kind + .5f) * 480.f + 233.f * u * scale;
    float y = 532.f - (p.z + .08f * v) * 335.f * scale;
    float r = (5.f + float(stable(id + 69081) % 17)) * scale;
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
void display(const std::vector<float> &field, const std::vector<Color> &bg)
{
    std::vector<std::uint8_t> rgb(W * H * 3);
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
void report(const std::array<Meter, 3> &m, unsigned frames, unsigned points, const std::string &path)
{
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
        double saved = 1. - double(m[n].sum) / m[0].sum;
        if ((n == 1 && saved < .65) || (n == 2 && saved < .80))
        {
            throw std::runtime_error("fill budget");
        }

        out << "],\"reduction\":" << saved << "}";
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

    auto bg = video ? backdrop() : std::vector<Color>{};
    std::vector<Point> cloud(n);
    std::vector<float> field(video ? W * H : 0);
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

        for (unsigned i = 0; i < n; i++)
        {
            auto p = cloud[i];
            int kind = i % 4;
            if (!(std::abs(p.x) < 3 && std::abs(p.y) < 3 && std::abs(p.z) < 3))
            {
                throw std::runtime_error("coordinate");
            }

            auto q = project(p, kind, i, .55f * std::sin(.024f * f));
            unsigned key = stable(i + 73) % 10000;
            measurements[0].add(kind, q.pixels());
            if (key < 2950)
            {
                measurements[1].add(kind, q.pixels());
            }

            if (key < 1750)
            {
                measurements[2].add(kind, q.pixels());
            }

            if (video)
            {
                deposit(field, q);
            }
        }
        if (video)
        {
            display(field, bg);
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
