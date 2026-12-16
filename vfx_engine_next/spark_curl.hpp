// 【模块职责】按三个倍频的三维 Simplex 势与局部涡环势，计算中心差分旋度速度场。
// 【上游入口与下游输出】离线粒子求导前传入局部米制坐标、秒数与种子，返回三分量旋度速度。
// 【线程模型与不变量】无共享缓存。有限差分与散度检验都用同一个 1/32 米空间步长。
// 【安全修改指南（供人类与轻量 AI 阅读）】改动哈希、势场或差分时须复测漏项负对照和 1 万随机种子。
#pragma once
#include "../zenith/physics/vectors.hpp"
#include <cstdint>

namespace zenith::sparks
{
using physics::Vector;
using Word = std::uint32_t;
constexpr double pitch = 1. / 32.;

inline Word hash(Word key, int x, int y, int z)
{
    key ^= Word(x) * 0x8da6b343U ^ Word(y) * 0xd8163841U ^ Word(z) * 0xcb1ab31fU;
    key ^= key >> 16;
    key *= 0x7feb352dU;
    key ^= key >> 15;
    key *= 0x846ca68bU;
    return key ^ (key >> 16);
}

struct Lattice
{
    int x;
    int y;
    int z;
};

inline Vector corner(Word seed, Lattice cell, Lattice shift, Vector relative, double unskew)
{
    // 单纯形各角采用紧支撑核 (1/2 − |r|²)⁴，各势分量独立选取棱中点梯度。
    constexpr Vector gradient[] = {
        {1, 1, 0}, {1, -1, 0}, {-1, 1, 0}, {-1, -1, 0},
        {1, 0, 1}, {1, 0, -1}, {-1, 0, 1}, {-1, 0, -1},
        {0, 1, 1}, {0, 1, -1}, {0, -1, 1}, {0, -1, -1},
    };
    const Vector vertex{shift.x - unskew, shift.y - unskew, shift.z - unskew};
    const Vector r = relative - vertex;
    const double weight = .5 - r.dot(r);
    if (weight <= 0.)
    {
        return {};
    }
    const Word bits = hash(seed, cell.x + shift.x, cell.y + shift.y, cell.z + shift.z);
    const Vector amplitude{
        gradient[bits % 12].dot(r), gradient[(bits >> 10) % 12].dot(r), gradient[(bits >> 20) % 12].dot(r),
    };
    const double square = weight * weight;
    return amplitude * (square * square);
}

inline Vector simplex(Vector at, Word seed)
{
    const double skew = (at.x + at.y + at.z) / 3.;
    const Lattice cell{
        int(std::floor(at.x + skew)), int(std::floor(at.y + skew)), int(std::floor(at.z + skew)),
    };
    const double unskew = (cell.x + cell.y + cell.z) / 6.;
    const Vector origin{cell.x - unskew, cell.y - unskew, cell.z - unskew};
    const Vector r = at - origin;
    // 相等时按 X、Y、Z 的顺序排，保证只有一个首轴和一个末轴。
    const int x = int(r.x >= r.y) + int(r.x >= r.z);
    const int y = int(r.y > r.x) + int(r.y >= r.z);
    const int z = int(r.z > r.x) + int(r.z > r.y);
    const Lattice first{x == 2, y == 2, z == 2};
    const Lattice second{x >= 1, y >= 1, z >= 1};
    return corner(seed, cell, {}, r, 0.) + corner(seed, cell, first, r, 1. / 6.)
        + corner(seed, cell, second, r, 1. / 3.) + corner(seed, cell, {1, 1, 1}, r, .5);
}

struct Turbulence
{
    Word seed;
    double seconds;

    Vector potential(Vector at) const
    {
        constexpr Vector axis{.36, -.48, .8};
        constexpr Vector drift{.13, -.19, .21};
        Vector value{};
        double frequency = 1.2;
        double strength = 4.;
        for (Word octave = 0; octave < 3; ++octave)
        {
            const Vector q = at * frequency + drift * (seconds * (octave + 1));
            value = value + simplex(q, seed + 0x9e3779b9U * octave) * strength;
            strength *= .25;
            frequency *= 2.;
        }
        // 演示器四个发射点。环向矢势的旋度在中心轴向卷吸，远端衰减。
        for (int i = 0; i < 4; ++i)
        {
            const Vector offset = at - Vector{3. * i, 0., 0.};
            const Vector around = axis.cross(offset);
            const double r = around.dot(around) - .48;
            const double z = axis.dot(offset);
            value = value + around * (.12 * std::exp(-3. * r * r - 4. * z * z));
        }
        return value;
    }

    Vector velocity(Vector at) const
    {
        constexpr Vector x{pitch, 0., 0.};
        constexpr Vector y{0., pitch, 0.};
        constexpr Vector z{0., 0., pitch};
        const Vector dx = potential(at + x) - potential(at - x);
        const Vector dy = potential(at + y) - potential(at - y);
        const Vector dz = potential(at + z) - potential(at - z);
        return Vector{dy.z - dz.y, dz.x - dx.z, dx.y - dy.x} * (.5 / pitch);
    }
};
} // namespace zenith::sparks
