// 同一 L160 入口的十二项凸体/接触数值检查。保留逐元素结果、固定折叠顺序和原指纹。
#pragma once
#include "contact_frame.hpp"
#include "kritika_phys_next.h"
#include <array>
#include <bit>
#include <cmath>
#include <cstdint>
#include <cstdio>
#include <limits>

namespace l160_numeric
{
namespace
{
constexpr std::uint64_t kFnvOffset = 14695981039346656037ULL;
constexpr std::uint64_t kFnvPrime = 1099511628211ULL;

void foldBytes(std::uint64_t &hash, const void *data, std::size_t bytes)
{
    const auto *p = static_cast<const std::uint8_t *>(data);
    for (std::size_t i = 0; i < bytes; ++i)
    {
        hash ^= p[i];
        hash *= kFnvPrime;
    }
}

void foldU32(std::uint64_t &hash, std::uint32_t v) { foldBytes(hash, &v, sizeof(v)); }
void foldFloat(std::uint64_t &hash, float v) { foldU32(hash, std::bit_cast<std::uint32_t>(v)); }
void foldDouble(std::uint64_t &hash, double v)
{
    const auto bits = std::bit_cast<std::uint64_t>(v);
    foldBytes(hash, &bits, sizeof(bits));
}

std::array<float, 24> makeCube(float ox, float oy, float oz, float half)
{
    std::array<float, 24> v{};
    for (int i = 0; i < 8; ++i)
    {
        v[3 * i + 0] = ox + ((i & 1) ? half : -half);
        v[3 * i + 1] = oy + ((i & 2) ? half : -half);
        v[3 * i + 2] = oz + ((i & 4) ? half : -half);
    }
    return v;
}

bool guardConvexNullAndBounds()
{
    const auto cube = makeCube(0.f, 0.f, 0.f, 0.5f);
    float out[4]{};
    return kp_convex(nullptr, 8, cube.data(), 8, out) == -1
        && kp_convex(cube.data(), 8, nullptr, 8, out) == -1
        && kp_convex(cube.data(), 8, cube.data(), 8, nullptr) == -1
        && kp_convex(cube.data(), 3, cube.data(), 8, out) == -1
        && kp_convex(cube.data(), 8, cube.data(), 3, out) == -1
        && kp_convex(cube.data(), 65537, cube.data(), 8, out) == -1;
}

bool guardConvexNanInf()
{
    const auto valid = makeCube(0.f, 0.f, 0.f, 0.5f);
    auto withNan = valid;
    auto withInf = valid;
    withNan[7] = std::numeric_limits<float>::quiet_NaN();
    withInf[11] = std::numeric_limits<float>::infinity();
    float out[4]{};
    return kp_convex(withNan.data(), 8, valid.data(), 8, out) == -1
        && kp_convex(valid.data(), 8, withNan.data(), 8, out) == -1
        && kp_convex(withInf.data(), 8, valid.data(), 8, out) == -1
        && kp_convex(valid.data(), 8, withInf.data(), 8, out) == -1;
}

bool guardConvexSeparated()
{
    const auto a = makeCube(0.f, 0.f, 0.f, 0.5f);
    const auto b = makeCube(1.5f, 0.02f, 0.03f, 0.5f);
    float out[4]{};
    return kp_convex(a.data(), 8, b.data(), 8, out) == 0;
}

bool guardConvexOverlapDepth()
{
    const auto a = makeCube(0.f, 0.f, 0.f, 0.5f);
    const auto b = makeCube(0.6f, 0.02f, 0.03f, 0.5f);
    float out[4]{};
    if (kp_convex(a.data(), 8, b.data(), 8, out) != 1) return false;
    const V n{out[0], out[1], out[2]};
    return finite(n) && std::isfinite(out[3])
        && std::abs(mag2(n) - 1.f) < 1.e-4f && std::abs(out[3] - 0.4f) < 1.e-4f;
}

bool guardConvexDegenerate()
{
    const std::array<float, 12> flat{0.f, 0.f, 0.f, 1.f, 0.f, 0.f, 0.f, 1.f, 0.f, 1.f, 1.f, 0.f};
    const auto cube = makeCube(0.f, 0.f, 0.f, 0.5f);
    float out[4]{0.f, 0.f, 0.f, 0.f};
    const int hit = kp_convex(flat.data(), 4, cube.data(), 8, out);
    return (hit == 0 || hit == 1 || hit == -2) && std::isfinite(out[0])
        && std::isfinite(out[1]) && std::isfinite(out[2]) && std::isfinite(out[3]);
}

bool guardConvexDeterministicSweep(std::uint64_t &hash)
{
    const auto base = makeCube(0.f, 0.f, 0.f, 0.5f);
    for (int k = 1; k <= 16; ++k)
    {
        const float dx = static_cast<float>(k) * 0.0625f;
        const auto other = makeCube(dx, 0.03125f, -0.015625f, 0.5f);
        float out[4]{0.f, 0.f, 0.f, 0.f};
        const int hit = kp_convex(base.data(), 8, other.data(), 8, out);
        if (hit < 0 || !std::isfinite(out[0]) || !std::isfinite(out[1])
            || !std::isfinite(out[2]) || !std::isfinite(out[3]))
        {
            return false;
        }
        foldU32(hash, static_cast<std::uint32_t>(hit));
        for (float val : out) foldFloat(hash, val);
    }
    return true;
}

bool guardContactOrthonormal()
{
    const std::array<V, 8> normals{{
        {1.f, 0.f, 0.f}, {-1.f, 0.f, 0.f}, {0.f, 1.f, 0.f}, {0.f, -1.f, 0.f},
        {0.f, 0.f, 1.f}, {0.f, 0.f, -1.f}, {0.8f, 0.6f, 0.f}, {0.75f, 0.5f, 0.4330127f},
    }};
    for (const V raw : normals)
    {
        const V n = unit(raw);
        const auto f = body::ContactFrame::from(n);
        if (!finite(f.across) || !finite(f.alongPlane)) return false;
        if (std::abs(mag2(f.across) - 1.f) > 1.e-5f || std::abs(mag2(f.alongPlane) - 1.f) > 1.e-5f
            || std::abs(dot(n, f.across)) > 1.e-5f || std::abs(dot(n, f.alongPlane)) > 1.e-5f
            || std::abs(dot(f.across, f.alongPlane)) > 1.e-5f)
        {
            return false;
        }
    }
    return true;
}

bool guardContactZeroNormalSafe()
{
    const auto f = body::ContactFrame::from({0.f, 0.f, 0.f});
    return finite(f.across) && finite(f.alongPlane);
}

bool guardContactConeBound()
{
    const V n{0.f, 1.f, 0.f};
    const auto f = body::ContactFrame::from(n);
    const std::array<V, 4> velocities{{
        {3.f, -2.f, 4.f}, {-5.f, -0.5f, 2.f}, {0.1f, -4.f, -0.1f}, {8.f, -0.25f, -6.f},
    }};
    for (const V vel : velocities)
    {
        float comp = 0.f;
        V shear{0.f, 0.f, 0.f};
        const V delta = f.update(n, vel, 1.0, comp, shear);
        const float tangent = std::sqrt(mag2(shear));
        if (!finite(delta) || !finite(shear) || !std::isfinite(comp)
            || comp < 0.f || tangent > 0.55f * comp + 1.e-5f)
        {
            return false;
        }
    }
    return true;
}

bool guardContactPolarSeparation()
{
    const V n{0.f, 1.f, 0.f};
    const auto f = body::ContactFrame::from(n);
    float comp = 0.f;
    V shear{0.f, 0.f, 0.f};
    const V delta = f.update(n, {0.2f, 5.f, -0.1f}, 1.0, comp, shear);
    return finite(delta) && comp == 0.f && mag2(shear) == 0.f;
}

bool guardContactEnergyDecay()
{
    const V n{0.f, 1.f, 0.f};
    const auto f = body::ContactFrame::from(n);
    V vel{3.f, 0.f, 4.f};
    float prevEnergy = mag2(vel);
    for (int tick = 0; tick < 64; ++tick)
    {
        vel.y -= 9.81f / 120.f;
        float comp = 0.f;
        V shear{0.f, 0.f, 0.f};
        for (int pass = 0; pass < 4; ++pass) vel += f.update(n, vel, 1.0, comp, shear);
        const float horiz = vel.x * vel.x + vel.z * vel.z;
        if (!finite(vel) || horiz > prevEnergy + 1.e-5f) return false;
        prevEnergy = horiz;
    }
    return prevEnergy < 25.f;
}

bool guardContactDeterministicSweep(std::uint64_t &hash)
{
    const V n = unit({0.3f, 0.8f, 0.5f});
    const auto f = body::ContactFrame::from(n);
    float comp = 0.25f;
    V shear{0.05f, -0.02f, 0.03f};
    for (int i = 0; i < 32; ++i)
    {
        const float t = static_cast<float>(i - 16) * 0.25f;
        const V vel{t, -1.5f + 0.0625f * static_cast<float>(i), -0.5f * t};
        const V delta = f.update(n, vel, 0.75, comp, shear);
        if (!finite(delta) || !finite(shear) || !std::isfinite(comp)) return false;
        foldFloat(hash, delta.x);
        foldFloat(hash, delta.y);
        foldFloat(hash, delta.z);
        foldFloat(hash, comp);
        const zenith::physics::ContactVector speed{static_cast<double>(t) * -0.5, static_cast<double>(t), 0.25};
        const zenith::physics::ContactVector prior{static_cast<double>(comp), 0.1, -0.1};
        const auto res = zenith::physics::contactSweep(speed, prior, 0.75, 0.55);
        foldDouble(hash, res.normal);
        foldDouble(hash, res.across);
        foldDouble(hash, res.along);
    }
    return true;
}

bool runNumericGuards(std::uint64_t &hash)
{
    struct Case { const char *name; bool ok; };
    const std::array<Case, 12> cases{{
        {"01_convex_null_and_bounds", guardConvexNullAndBounds()},
        {"02_convex_nan_inf_reject", guardConvexNanInf()},
        {"03_convex_separated", guardConvexSeparated()},
        {"04_convex_overlap_depth", guardConvexOverlapDepth()},
        {"05_convex_degenerate", guardConvexDegenerate()},
        {"06_convex_determinism_sweep", guardConvexDeterministicSweep(hash)},
        {"07_contact_orthonormal", guardContactOrthonormal()},
        {"08_contact_zero_normal_safe", guardContactZeroNormalSafe()},
        {"09_contact_cone_bound", guardContactConeBound()},
        {"10_contact_polar_separation", guardContactPolarSeparation()},
        {"11_contact_energy_decay", guardContactEnergyDecay()},
        {"12_contact_determinism_sweep", guardContactDeterministicSweep(hash)},
    }};
    bool allOk = true;
    for (const auto &c : cases)
    {
        std::printf("[%s] %s\n", c.ok ? "PASS" : "FAIL", c.name);
        allOk = allOk && c.ok;
    }
    return allOk;
}

} // namespace

inline bool check()
{
    std::uint64_t hash = kFnvOffset;
    const bool ok = runNumericGuards(hash);
    std::printf("FNV1A_HASH=0x%016llx\n", static_cast<unsigned long long>(hash));
    return ok;
}
} // namespace l160_numeric
