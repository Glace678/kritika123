// 【模块职责】提供与服务端 SweptColliderCCD / ServerPhysicsWorld 等价的双精度 Minkowski AABB Slab 求解与 4 轮多平面滑行原语。
// 【上游入口与下游输出】接收起点、位移或目标点、半尺寸与障碍盒切片，输出权威截停或有界多平面滑行结果。
// 【线程模型与不变量】纯函数无共享状态、无动态分配；严格遵循 X>Y>Z 轴序、mtvNormal、SKIN_EPS=1e-4 世界空间回退与 4 轮滑行。
// 【安全修改指南（供人类与轻量 AI 阅读）】严禁改写服务端契约；改动后须复跑 l161_server_parity_ccd_test 与 Java 对账。
#pragma once

#include "vectors.hpp"
#include <algorithm>
#include <array>
#include <cmath>
#include <limits>
#include <span>

namespace zenith::physics::l161
{
inline constexpr double kServerBackoff = 1.0e-6;
inline constexpr double kServerSkinEps = 1.0e-4;
inline constexpr double kServerMicroStepEps = 1.0e-6;
inline constexpr double kZeroAxisThreshold = 1.0e-12;
inline constexpr unsigned kServerMaxSlideIterations = 4;
inline constexpr unsigned kDefaultMaxSlideIterations = 6;
inline constexpr unsigned kMaxAllowedSlideIterations = 16;
inline constexpr Vector kServerActorHull{0.2, 0.35, 0.2};

enum class SweepPolicy
{
    ServerParityStop,
    ServerParitySlide,
    SlideProjected,
};

enum class QueryStatus
{
    Ok,
    InvalidInput,
};

struct AabbObstacle
{
    int id = 0;
    Vector min{};
    Vector max{};
};

struct HitResult
{
    QueryStatus status = QueryStatus::Ok;
    bool hit = false;
    int id = -1;
    double fraction = 0.0;
    Vector normal{};
};

struct SweepResult
{
    QueryStatus status = QueryStatus::Ok;
    bool hit = false;
    bool initialOverlap = false;
    int hitId = -1;
    double fraction = 1.0;
    Vector normal{};
    Vector position{};
    unsigned iterations = 0;
};

namespace detail
{
inline double axisValue(Vector value, int axis)
{
    if (axis == 0) { return value.x; }
    if (axis == 1) { return value.y; }
    return value.z;
}
inline Vector axisNormal(int axis, double sign)
{
    if (axis == 0) { return {sign, 0.0, 0.0}; }
    if (axis == 1) { return {0.0, sign, 0.0}; }
    return {0.0, 0.0, sign};
}
inline double safeDivide(double num, double den, double rawDen)
{
    if (den != 0.0) { return num / den; }
    if (num == 0.0) { return 0.0; }
    const bool sameSign = (num > 0.0) == (rawDen > 0.0);
    return sameSign ? std::numeric_limits<double>::infinity()
                    : -std::numeric_limits<double>::infinity();
}
inline double positiveOrZero(double value) { return value > 0.0 ? value : 0.0; }
inline bool isFiniteVector(Vector value)
{
    return std::isfinite(value.x) && std::isfinite(value.y) && std::isfinite(value.z);
}
inline bool isValidHalfExtent(Vector half)
{
    return isFiniteVector(half) && half.x >= 0.0 && half.y >= 0.0 && half.z >= 0.0;
}
inline bool isValidObstacle(const AabbObstacle &box)
{
    if (!isFiniteVector(box.min) || !isFiniteVector(box.max)) { return false; }
    return box.min.x <= box.max.x && box.min.y <= box.max.y && box.min.z <= box.max.z;
}
inline bool validateObstacles(std::span<const AabbObstacle> obstacles)
{
    for (const auto &box : obstacles) { if (!isValidObstacle(box)) { return false; } }
    return true;
}
inline bool isZeroVector(Vector value) { return value.x == 0.0 && value.y == 0.0 && value.z == 0.0; }
inline double safeLength(Vector value)
{
    const double maxComp = value.maxAbs();
    if (maxComp == 0.0) { return 0.0; }
    const double sx = value.x / maxComp, sy = value.y / maxComp, sz = value.z / maxComp;
    const double len = maxComp * std::sqrt(sx * sx + sy * sy + sz * sz);
    return std::isfinite(len) ? len : std::numeric_limits<double>::max();
}
inline double safeAdvanceFraction(double hitT, double segLen)
{
    if (hitT <= 0.0) { return 0.0; }
    double backoffT = 0.0;
    if (segLen <= 0.0) { backoffT = hitT; }
    else if (std::isfinite(segLen)) { backoffT = std::min(hitT, kServerSkinEps / segLen); }
    double safeT = positiveOrZero(hitT - backoffT);
    if (safeT >= hitT) { safeT = positiveOrZero(std::nextafter(hitT, 0.0)); }
    return safeT;
}
inline bool expandedSlabBounds(int axis, Vector origin, Vector half, const AabbObstacle &box,
                               double &lo, double &hi)
{
    const double bMin = axisValue(box.min, axis), bMax = axisValue(box.max, axis);
    const double h = axisValue(half, axis), p = axisValue(origin, axis);
    lo = bMin - h - p;
    hi = bMax + h - p;
    if (std::isfinite(lo) && std::isfinite(hi)) { return false; }
    lo = bMin * 0.25 - h * 0.25 - p * 0.25;
    hi = bMax * 0.25 + h * 0.25 - p * 0.25;
    return true;
}
inline bool isStrictlyOverlappingBox(Vector origin, Vector half, const AabbObstacle &box)
{
    for (int axis = 0; axis < 3; ++axis)
    {
        double lo = 0.0, hi = 0.0;
        expandedSlabBounds(axis, origin, half, box, lo, hi);
        if (!(lo < 0.0 && hi > 0.0)) { return false; }
    }
    return true;
}
inline bool isStrictlyOverlappingAny(Vector origin, Vector half,
                                     std::span<const AabbObstacle> obstacles)
{
    for (const auto &box : obstacles) { if (isStrictlyOverlappingBox(origin, half, box)) { return true; } }
    return false;
}
struct SlabInterval
{
    double enter = -std::numeric_limits<double>::infinity();
    double exit = std::numeric_limits<double>::infinity();
    Vector normal{};
    bool degenerateAxis = false;
};
inline bool updateSlabAxis(int axis, Vector origin, Vector delta, Vector half,
                           const AabbObstacle &box, SlabInterval &slab)
{
    double a = 0.0, end = 0.0;
    const bool scaled = expandedSlabBounds(axis, origin, half, box, a, end);
    const double rawV = axisValue(delta, axis);
    const double v = scaled ? rawV * 0.25 : rawV;
    if (rawV == 0.0)
    {
        return !(a > 0.0 || end < 0.0 || ((a == 0.0 || end == 0.0) && a != end));
    }
    if (a == end) { slab.degenerateAxis = true; }
    const double t0 = safeDivide(a, v, rawV), t1 = safeDivide(end, v, rawV);
    const double nearT = std::min(t0, t1), farT = std::max(t0, t1);
    if (nearT > slab.enter)
    {
        slab.enter = nearT;
        slab.normal = axisNormal(axis, rawV > 0.0 ? -1.0 : 1.0);
    }
    slab.exit = std::min(slab.exit, farT);
    return slab.exit >= slab.enter;
}
inline Vector mtvNormal(Vector origin, Vector half, const AabbObstacle &box)
{
    double bestDepth = std::numeric_limits<double>::infinity();
    int bestAxis = 0;
    double bestSign = -1.0;
    for (int axis = 0; axis < 3; ++axis)
    {
        double a = 0.0, end = 0.0;
        expandedSlabBounds(axis, origin, half, box, a, end);
        const double distMin = std::abs(a), distMax = std::abs(end);
        const double depth = distMin <= distMax ? distMin : distMax;
        const double sign = distMin <= distMax ? -1.0 : 1.0;
        if (depth < bestDepth)
        {
            bestDepth = depth;
            bestAxis = axis;
            bestSign = sign;
        }
    }
    return axisNormal(bestAxis, bestSign);
}
inline HitResult sweepAgainstBox(Vector origin, Vector delta, Vector half,
                                 const AabbObstacle &box)
{
    SlabInterval slab{};
    for (int axis = 0; axis < 3; ++axis)
    {
        if (!updateSlabAxis(axis, origin, delta, half, box, slab)) { return {}; }
    }
    const bool zeroExitAllowed = slab.enter == 0.0 && slab.degenerateAxis;
    if (slab.exit < 0.0 || slab.enter > 1.0 || (slab.exit == 0.0 && !zeroExitAllowed)) { return {}; }
    if (slab.enter < 0.0 || isZeroVector(slab.normal)) { slab.normal = mtvNormal(origin, half, box); }
    return {QueryStatus::Ok, true, box.id, positiveOrZero(slab.enter), slab.normal};
}
inline bool isBetterHit(const HitResult &candidate, const HitResult &best)
{
    if (!best.hit || candidate.fraction < best.fraction) { return true; }
    return candidate.fraction == best.fraction && candidate.id < best.id;
}
inline HitResult firstHitValidated(Vector origin, Vector delta, Vector half,
                                   std::span<const AabbObstacle> obstacles)
{
    HitResult best{};
    for (const auto &box : obstacles)
    {
        const HitResult candidate = sweepAgainstBox(origin, delta, half, box);
        if (candidate.hit && isBetterHit(candidate, best)) { best = candidate; }
    }
    return best;
}

inline bool hasParallelNormal(const std::array<Vector, 3> &normals, unsigned count, Vector normal)
{
    for (unsigned i = 0; i < count; ++i)
    {
        if (normals[i].dot(normal) > 0.999999) { return true; }
    }
    return false;
}

inline Vector projectTwoPlanes(Vector remaining, Vector first, Vector second)
{
    const Vector crease = first.cross(second);
    const double creaseSq = crease.dot(crease);
    if (creaseSq <= kZeroAxisThreshold * kZeroAxisThreshold) { return {0.0, 0.0, 0.0}; }
    return crease * (remaining.dot(crease) / creaseSq);
}
inline Vector projectSlideDisplacement(Vector remaining, const std::array<Vector, 3> &normals,
                                       unsigned count, Vector originalDelta)
{
    Vector projected{0.0, 0.0, 0.0};
    if (count == 1)
    {
        const double into = remaining.dot(normals[0]);
        projected = into < 0.0 ? remaining - normals[0] * into : remaining;
    }
    else if (count == 2) { projected = projectTwoPlanes(remaining, normals[0], normals[1]); }
    return projected.dot(originalDelta) <= 0.0 ? Vector{0.0, 0.0, 0.0} : projected;
}
inline bool deltaFinite(Vector origin, Vector target)
{
    return std::isfinite(target.x - origin.x) && std::isfinite(target.y - origin.y)
           && std::isfinite(target.z - origin.z);
}
inline Vector midpoint(Vector origin, Vector target)
{
    return {origin.x * 0.5 + target.x * 0.5, origin.y * 0.5 + target.y * 0.5,
            origin.z * 0.5 + target.z * 0.5};
}
inline bool isValidQueryInput(Vector a, Vector b, Vector half,
                              std::span<const AabbObstacle> obstacles)
{
    return isFiniteVector(a) && isFiniteVector(b) && isValidHalfExtent(half)
           && validateObstacles(obstacles);
}
inline SweepResult makeInvalidSweep(Vector origin)
{
    const Vector safePos = isFiniteVector(origin) ? origin : Vector{0.0, 0.0, 0.0};
    return {QueryStatus::InvalidInput, false, false, -1, 0.0, {}, safePos, 0};
}
inline Vector removeNormalPenetration(Vector remaining, Vector normal)
{
    const double normalLenSq = normal.dot(normal);
    if (normalLenSq <= 0.0) { return {0.0, 0.0, 0.0}; }
    const double into = remaining.dot(normal);
    if (into >= 0.0) { return remaining; }
    return remaining - normal * (into / normalLenSq);
}
inline bool penetratesPriorPlanes(Vector slide,
                                  const std::array<Vector, kServerMaxSlideIterations> &normals,
                                  unsigned count)
{
    for (unsigned i = 0; i < count; ++i) { if (slide.dot(normals[i]) < 0.0) { return true; } }
    return false;
}
inline SweepResult runServerParityStop(Vector origin, Vector delta, Vector half,
                                       std::span<const AabbObstacle> obstacles)
{
    const HitResult hit = firstHitValidated(origin, delta, half, obstacles);
    if (!hit.hit) { return {QueryStatus::Ok, false, false, -1, 1.0, {}, origin + delta, 1}; }
    const double safeT = safeAdvanceFraction(hit.fraction, safeLength(delta));
    const bool overlap = hit.fraction == 0.0 && isStrictlyOverlappingAny(origin, half, obstacles);
    return {QueryStatus::Ok, true, overlap, hit.id, hit.fraction, hit.normal,
            origin + delta * safeT, 1};
}
inline SweepResult runServerParitySlide(Vector origin, Vector delta, Vector half,
                                        std::span<const AabbObstacle> obstacles)
{
    Vector current = origin, remaining = delta;
    SweepResult result{QueryStatus::Ok, false, false, -1, 1.0, {}, origin, 0};
    std::array<Vector, kServerMaxSlideIterations> hitNormals{};
    unsigned normalCount = 0;
    for (unsigned iter = 0; iter < kServerMaxSlideIterations; ++iter)
    {
        result.iterations = iter + 1;
        const HitResult hit = firstHitValidated(current, remaining, half, obstacles);
        if (!hit.hit) { result.position = current + remaining; return result; }
        if (!result.hit)
        {
            result.hit = true;
            result.initialOverlap = hit.fraction == 0.0
                                    && isStrictlyOverlappingAny(origin, half, obstacles);
            result.hitId = hit.id;
            result.fraction = hit.fraction;
            result.normal = hit.normal;
        }
        const double safeT = safeAdvanceFraction(hit.fraction, safeLength(remaining));
        current = current + remaining * safeT;
        const Vector slide = removeNormalPenetration(remaining * positiveOrZero(1.0 - safeT),
                                                     hit.normal);
        if (safeLength(slide) <= kServerMicroStepEps
            || penetratesPriorPlanes(slide, hitNormals, normalCount)) { break; }
        hitNormals[normalCount++] = hit.normal;
        remaining = slide;
    }
    result.position = current;
    return result;
}
struct SlideState
{
    Vector current{};
    Vector remaining{};
    std::array<Vector, 3> activeNormals{};
    unsigned normalCount = 0;
};
inline bool advanceSlideStep(Vector delta, Vector half, std::span<const AabbObstacle> obstacles,
                             SlideState &state, SweepResult &result)
{
    const double epsSq = kZeroAxisThreshold * kZeroAxisThreshold;
    const HitResult hit = firstHitValidated(state.current, state.remaining, half, obstacles);
    if (!hit.hit) { state.current = state.current + state.remaining; return false; }
    if (!result.hit)
    {
        result.hit = true;
        result.hitId = hit.id;
        result.fraction = hit.fraction;
        result.normal = hit.normal;
    }
    const double safeT = safeAdvanceFraction(hit.fraction, safeLength(state.remaining));
    state.current = state.current + state.remaining * safeT;
    if (hit.normal.dot(hit.normal) <= epsSq
        || hasParallelNormal(state.activeNormals, state.normalCount, hit.normal)
        || state.normalCount >= state.activeNormals.size()) { return false; }
    state.activeNormals[state.normalCount++] = hit.normal;
    state.remaining = projectSlideDisplacement(state.remaining * (1.0 - safeT), state.activeNormals,
                                               state.normalCount, delta);
    return state.remaining.dot(state.remaining) > epsSq;
}
inline SweepResult runSlideProjected(Vector origin, Vector delta, Vector half,
                                     std::span<const AabbObstacle> obstacles,
                                     unsigned maxIterations)
{
    if (isStrictlyOverlappingAny(origin, half, obstacles))
    {
        const HitResult hit = firstHitValidated(origin, delta, half, obstacles);
        return {QueryStatus::Ok, hit.hit, true, hit.id, 0.0, hit.normal, origin, 1};
    }
    SweepResult result{QueryStatus::Ok, false, false, -1, 1.0, {}, origin, 0};
    SlideState state{origin, delta, {}, 0};
    for (unsigned step = 0; step < maxIterations; ++step)
    {
        result.iterations = step + 1;
        if (!advanceSlideStep(delta, half, obstacles, state, result)) { break; }
    }
    result.position = state.current;
    return result;
}
inline SweepResult dispatchSweep(Vector origin, Vector delta, Vector half,
                                 std::span<const AabbObstacle> obstacles, SweepPolicy policy,
                                 unsigned maxSlideIterations)
{
    if (policy == SweepPolicy::ServerParityStop) { return runServerParityStop(origin, delta, half, obstacles); }
    if (policy == SweepPolicy::ServerParitySlide) { return runServerParitySlide(origin, delta, half, obstacles); }
    const unsigned clamped = std::clamp(maxSlideIterations, 1u, kMaxAllowedSlideIterations);
    return runSlideProjected(origin, delta, half, obstacles, clamped);
}
inline SweepResult sweepSegmentToTarget(Vector origin, Vector target, Vector half,
                                        std::span<const AabbObstacle> obstacles,
                                        SweepPolicy policy, unsigned maxSlideIterations)
{
    SweepResult res = dispatchSweep(origin, target - origin, half, obstacles, policy,
                                    maxSlideIterations);
    if (res.status == QueryStatus::Ok && !res.hit) { res.position = target; }
    return res;
}
} // namespace detail

inline HitResult firstHit(Vector origin, Vector delta, Vector half,
                          std::span<const AabbObstacle> obstacles)
{
    if (!detail::isValidQueryInput(origin, delta, half, obstacles))
    {
        return {QueryStatus::InvalidInput, false, -1, 0.0, {}};
    }
    return detail::firstHitValidated(origin, delta, half, obstacles);
}
inline SweepResult sweepDelta(Vector origin, Vector delta, Vector half,
                              std::span<const AabbObstacle> obstacles,
                              SweepPolicy policy = SweepPolicy::ServerParitySlide,
                              unsigned maxSlideIterations = kDefaultMaxSlideIterations)
{
    if (!detail::isValidQueryInput(origin, delta, half, obstacles)) { return detail::makeInvalidSweep(origin); }
    return detail::dispatchSweep(origin, delta, half, obstacles, policy, maxSlideIterations);
}
inline SweepResult sweepToTarget(Vector origin, Vector target, Vector half,
                                 std::span<const AabbObstacle> obstacles,
                                 SweepPolicy policy = SweepPolicy::ServerParitySlide,
                                 unsigned maxSlideIterations = kDefaultMaxSlideIterations)
{
    if (!detail::isValidQueryInput(origin, target, half, obstacles)) { return detail::makeInvalidSweep(origin); }
    if (detail::deltaFinite(origin, target))
    {
        return detail::sweepSegmentToTarget(origin, target, half, obstacles, policy,
                                            maxSlideIterations);
    }
    const Vector mid = detail::midpoint(origin, target);
    const SweepResult first = detail::sweepSegmentToTarget(origin, mid, half, obstacles, policy,
                                                           maxSlideIterations);
    if (first.hit || first.status != QueryStatus::Ok) { return first; }
    return detail::sweepSegmentToTarget(mid, target, half, obstacles, policy, maxSlideIterations);
}
} // namespace zenith::physics::l161
