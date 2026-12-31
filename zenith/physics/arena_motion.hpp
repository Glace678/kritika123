// 【模块职责】双人练习室等质量水平胶囊接触、竖直重力和边界，向量路径只加速相同的四坐标积分。
// 【上游入口与下游输出】Arena::step 传入本帧和经硬件检查的后端，写回位置、速度、计数器。
// 【线程模型与不变量】位置修正与冲量分离；顿帧角色不能被挤动，所有后端保留乘法与加法的顺序。
// 【安全修改指南（供人类与轻量 AI 阅读）】改动后跑四路逐字节对账及强制标量；不可将缺失指令集记作通过。
#pragma once
#include "arena_frame.hpp"
#include "contact.hpp"
#include <algorithm>
#include <cmath>

#if defined(__GNUC__) && (defined(__x86_64__) || defined(__i386__)) && !defined(ZENITH_FORCE_SCALAR)
#include <immintrin.h>
#define ZENITH_ARENA_X86 1
#endif

namespace zenith::duel
{
inline bool supported(unsigned mode)
{
#ifdef ZENITH_ARENA_X86
    if (mode == 2)
    {
        return __builtin_cpu_supports("avx2");
    }
    if (mode == 1)
    {
        return __builtin_cpu_supports("sse2");
    }
#endif
    return mode == 0;
}

inline int axis(int pair)
{
    return pair == 2 ? -1 : pair;
}

inline void velocity(Actor &actor)
{
    const auto &state = actor.state;
    const int x = axis(state[Word] & 3);
    const int z = axis((state[Word] >> 2) & 3);
    const double scale = x != 0 && z != 0 ? 0.7071067811865476 : 1.0;
    const double speed = state[Dash] > 0 ? 9.0 : 0.45;
    const double retain = state[Dash] > 0 ? 0.0 : 0.93;
    actor.vx = retain * actor.vx + x * scale * speed;
    actor.vz = retain * actor.vz + z * scale * speed;
    actor.vy -= 9.80665 * dt;
    actor.y += actor.vy * dt;
    if (actor.y < 0)
    {
        actor.y = 0;
        actor.vy = 0;
    }
}

inline void writePair(Actor &actor, const double *values)
{
    if (!actor.held())
    {
        actor.x = values[0];
        actor.z = values[1];
    }
}

#ifdef ZENITH_ARENA_X86
__attribute__((target("sse2"), noinline))
inline void integrateSse(Actor &a, Actor &b)
{
    const __m128d seconds = _mm_set1_pd(dt);
    for (Actor *actor : {&a, &b})
    {
        const __m128d p = _mm_set_pd(actor->z, actor->x);
        const __m128d v = _mm_set_pd(actor->vz, actor->vx);
        double pair[2];
        _mm_storeu_pd(pair, _mm_add_pd(p, _mm_mul_pd(seconds, v)));
        writePair(*actor, pair);
    }
}

__attribute__((target("avx2"), noinline))
inline void integrateAvx(Actor &a, Actor &b)
{
    const __m256d p = _mm256_set_pd(b.z, a.z, b.x, a.x);
    const __m256d v = _mm256_set_pd(b.vz, a.vz, b.vx, a.vx);
    const __m256d advanced = _mm256_add_pd(p, _mm256_mul_pd(_mm256_set1_pd(dt), v));
    // 从按轴平铺的 [x0,x1,z0,z1] 恢复为两个角色独立的 [x,z]。
    double pairs[4];
    _mm256_storeu_pd(pairs, _mm256_permute4x64_pd(advanced, 0xd8));
    writePair(a, pairs);
    writePair(b, pairs + 2);
}
#endif

inline void integrate(Actor &a, Actor &b, unsigned mode)
{
    for (Actor *actor : {&a, &b})
    {
        if (!actor->held())
        {
            velocity(*actor);
        }
    }
#ifdef ZENITH_ARENA_X86
    if (mode == 2)
    {
        integrateAvx(a, b);
        return;
    }
    if (mode == 1)
    {
        integrateSse(a, b);
        return;
    }
#else
    static_cast<void>(mode);
#endif
    for (Actor *actor : {&a, &b})
    {
        if (!actor->held())
        {
            actor->x += actor->vx * dt;
            actor->z += actor->vz * dt;
        }
    }
}

inline bool bound(Actor &actor, Counts &counts)
{
    constexpr double edge = 12.0;
    bool clamped = false;
    if (std::abs(actor.x) > edge)
    {
        actor.x = actor.x > 0 ? edge : -edge;
        actor.vx = 0;
        counts[Walls]++;
        clamped = true;
    }
    if (std::abs(actor.z) > edge)
    {
        actor.z = actor.z > 0 ? edge : -edge;
        actor.vz = 0;
        counts[Walls]++;
        clamped = true;
    }
    return clamped;
}

inline double zeroOverlapNormalX(const Actor &a, const Actor &b, double diameter)
{
    constexpr double edge = 12.0;
    if (a.held())
    {
        return b.x + diameter > edge ? -1.0 : 1.0;
    }
    if (b.held())
    {
        return a.x - diameter < -edge ? -1.0 : 1.0;
    }
    return a.x + diameter > edge ? -1.0 : 1.0;
}

inline void placeSeparated(Actor &mover, const Actor &anchor, double ux, double uz, double diameter)
{
    constexpr double edge = 12.0;
    if (std::abs(anchor.x + ux * diameter) > edge)
    {
        ux = -ux;
    }
    if (std::abs(anchor.z + uz * diameter) > edge)
    {
        uz = -uz;
    }
    mover.x = anchor.x + ux * diameter;
    mover.z = anchor.z + uz * diameter;
}

inline void impulse(Frame &frame, double nx, double nz, double mass)
{
    auto &a = frame.left;
    auto &b = frame.right;
    const double rightX = b.held() ? 0.0 : b.vx;
    const double leftX = a.held() ? 0.0 : a.vx;
    const double rightZ = b.held() ? 0.0 : b.vz;
    const double leftZ = a.held() ? 0.0 : a.vz;
    const double dx = rightX - leftX;
    const double dz = rightZ - leftZ;
    const double normal = dx * nx + dz * nz;
    const double slip = dz * nx - dx * nz;
    const auto delta = physics::contactSweep({normal, slip, 0}, {}, mass, .42);
    if (delta.normal == 0 && delta.across == 0)
    {
        return;
    }
    const double px = delta.normal * nx - delta.across * nz;
    const double pz = delta.normal * nz + delta.across * nx;
    if (!a.held())
    {
        a.vx -= px;
        a.vz -= pz;
    }
    if (!b.held())
    {
        b.vx += px;
        b.vz += pz;
    }
    if (delta.across != 0)
    {
        frame.counts[Friction]++;
    }
}

inline void contact(Frame &frame)
{
    auto &a = frame.left;
    auto &b = frame.right;
    if ((a.held() && b.held()) || std::abs(a.y - b.y) > 1.0)
    {
        return;
    }
    const double dx = b.x - a.x;
    const double dz = b.z - a.z;
    const double square = dx * dx + dz * dz;
    constexpr double diameter = .76;
    if (square >= diameter * diameter)
    {
        return;
    }
    const double distance = std::sqrt(square);
    const double nx = distance > 0.0 ? dx / distance : zeroOverlapNormalX(a, b, diameter);
    const double nz = distance > 0.0 ? dz / distance : 0.0;
    const double mass = a.held() || b.held() ? 1.0 : 0.5;
    const double push = (diameter - distance) * mass;
    frame.counts[Contacts]++;
    if (!a.held())
    {
        a.x -= nx * push;
        a.z -= nz * push;
    }
    if (!b.held())
    {
        b.x += nx * push;
        b.z += nz * push;
    }
    impulse(frame, nx, nz, mass);
}

inline void resolveResidual(Frame &frame, bool clampedA, bool clampedB)
{
    auto &a = frame.left;
    auto &b = frame.right;
    if ((!clampedA && !clampedB) || (a.held() && b.held()) || std::abs(a.y - b.y) > 1.0)
    {
        return;
    }
    const double dx = b.x - a.x;
    const double dz = b.z - a.z;
    const double square = dx * dx + dz * dz;
    constexpr double diameter = .76;
    if (square >= diameter * diameter)
    {
        return;
    }
    const double distance = std::sqrt(square);
    const double nx = distance > 0.0 ? dx / distance : zeroOverlapNormalX(a, b, diameter);
    const double nz = distance > 0.0 ? dz / distance : 0.0;
    if (a.held() || (clampedA && !clampedB && !b.held()))
    {
        placeSeparated(b, a, nx, nz, diameter);
    }
    else
    {
        placeSeparated(a, b, -nx, -nz, diameter);
    }
}

inline void move(Frame &frame, unsigned mode)
{
    integrate(frame.left, frame.right, mode);
    bound(frame.left, frame.counts);
    bound(frame.right, frame.counts);
    contact(frame);
    const bool clampedA = bound(frame.left, frame.counts);
    const bool clampedB = bound(frame.right, frame.counts);
    if (clampedA || clampedB)
    {
        resolveResidual(frame, clampedA, clampedB);
        bound(frame.left, frame.counts);
        bound(frame.right, frame.counts);
    }
}

// 精确求相对水平线段最近点；先裁掉竖直区间分离的时段，避免二维投影误判。
inline constexpr double HitRadius = 1.8;
inline constexpr double HitHalfHeight = 1.4;

struct OverlapSpan
{
    double lo = 0;
    double hi = 1;
    double at = 0;
    bool vertical = false;
    bool matched = false;
};

inline OverlapSpan measureOverlap(const Frame &start, const Frame &end)
{
    const double h = start.right.y - start.left.y;
    const double dh = (end.right.y - end.left.y) - h;
    double lo = 0;
    double hi = 1;
    if (dh != 0)
    {
        const double enter = (-HitHalfHeight - h) / dh;
        const double leave = (HitHalfHeight - h) / dh;
        lo = std::max(lo, std::min(enter, leave));
        hi = std::min(hi, std::max(enter, leave));
        if (lo > hi)
        {
            return {lo, hi};
        }
    }
    else if (std::abs(h) > HitHalfHeight)
    {
        return {};
    }
    double x = start.right.x - start.left.x;
    double z = start.right.z - start.left.z;
    const double dx = (end.right.x - end.left.x) - x;
    const double dz = (end.right.z - end.left.z) - z;
    const double speed = dx * dx + dz * dz;
    const double nearest = speed > 0.0 ? -(x * dx + z * dz) / speed : lo;
    const double at = std::min(hi, std::max(lo, nearest));
    x += at * dx;
    z += at * dz;
    return {lo, hi, at, true, x * x + z * z <= HitRadius * HitRadius};
}

inline bool overlap(const Frame &start, const Frame &end)
{
    return measureOverlap(start, end).matched;
}
} // namespace zenith::duel
