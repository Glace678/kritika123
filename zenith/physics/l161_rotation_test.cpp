// 【模块职责】验证 rotation.hpp 标准异常类型与四元数归一化、指数映射的边界安全性与精度。
// 【上游入口与下游输出】独立 C++20 回归入口，直接调用 advanceIsotropic、exponential 与 Rotation::normalized 并返回进程码。
// 【线程模型与不变量】纯内存无状态数学用例；非有限、零模与超大转角输入不得产出 NaN，非法步进必须抛出 std::invalid_argument。
// 【安全修改指南（供人类与轻量 AI 阅读）】用 g++ -std=c++20 -O3 -Wall -Wextra -Werror 编译运行，保持异常、溢出与小角精度用例全绿。
#include "rotation.hpp"
#include <cmath>
#include <cstdio>
#include <cstring>
#include <exception>
#include <limits>
#include <stdexcept>

namespace
{
using zenith::physics::Rotation;
using zenith::physics::Vector;
using zenith::physics::advanceIsotropic;
using zenith::physics::exponential;

int failures = 0;

void expect(bool condition, const char *label)
{
    if (!condition)
    {
        std::fprintf(stderr, "FAIL: %s\n", label);
        ++failures;
    }
}

bool isFiniteRotation(Rotation q)
{
    return std::isfinite(q.scalar) && std::isfinite(q.axis.x) && std::isfinite(q.axis.y) && std::isfinite(q.axis.z);
}

bool isIdentity(Rotation q)
{
    return q.scalar == 1.0 && q.axis.x == 0.0 && q.axis.y == 0.0 && q.axis.z == 0.0;
}

bool isUnit(Rotation q, double tol = 1.e-12)
{
    return isFiniteRotation(q) && std::abs(q.norm2() - 1.0) <= tol;
}

void expectInvalidStepThrows(Rotation current, Vector rate, double seconds, const char *label)
{
    bool caughtInvalidArg = false;
    bool caughtStdException = false;
    bool caughtRaw = false;
    bool messageMatches = false;
    try
    {
        (void)advanceIsotropic(current, rate, seconds);
    }
    catch (const std::invalid_argument &error)
    {
        caughtInvalidArg = true;
        caughtStdException = true;
        messageMatches = std::strstr(error.what(), "invalid rotation step") != nullptr;
    }
    catch (const std::exception &)
    {
        caughtStdException = true;
    }
    catch (const char *)
    {
        caughtRaw = true;
    }
    expect(caughtInvalidArg && caughtStdException && !caughtRaw && messageMatches, label);
}

void testAdvanceIsotropicExceptions()
{
    const double qnan = std::numeric_limits<double>::quiet_NaN();
    const double inf = std::numeric_limits<double>::infinity();
    expectInvalidStepThrows({}, {1.0, 0.0, 0.0}, 2.0, "advanceIsotropic seconds>1 throws std::invalid_argument");
    expectInvalidStepThrows({}, {1.0, 0.0, 0.0}, qnan, "advanceIsotropic NaN seconds throws std::invalid_argument");
    expectInvalidStepThrows({}, {inf, 0.0, 0.0}, 0.01, "advanceIsotropic Inf rate throws std::invalid_argument");
    expectInvalidStepThrows({0.0, {0.0, 0.0, 0.0}}, {1.0, 0.0, 0.0}, 0.01,
                            "advanceIsotropic zero attitude throws std::invalid_argument");

    const Rotation stepped = advanceIsotropic({}, {0.0, 0.0, 1.0}, 0.1);
    const double expectedAngle = std::asin(0.1);
    expect(isUnit(stepped, 1.e-14), "advanceIsotropic valid step returns unit quaternion");
    expect(std::abs(stepped.scalar - std::cos(0.5 * expectedAngle)) < 1.e-14 &&
               std::abs(stepped.axis.z - std::sin(0.5 * expectedAngle)) < 1.e-14,
           "advanceIsotropic valid step matches discrete Euler-Poincare z-rotation");
    const Rotation reversed = advanceIsotropic(stepped, {0.0, 0.0, 1.0}, -0.1);
    expect(std::abs(reversed.scalar - 1.0) < 1.e-14 && reversed.axis.maxAbs() < 1.e-14,
           "advanceIsotropic forward+backward returns to identity");
}

void testNormalizedGuards()
{
    const double qnan = std::numeric_limits<double>::quiet_NaN();
    const double inf = std::numeric_limits<double>::infinity();
    const double denorm = std::numeric_limits<double>::denorm_min();

    expect(isIdentity(Rotation{0.0, {0.0, 0.0, 0.0}}.normalized()), "zero quaternion normalizes to identity");
    expect(isIdentity(Rotation{-0.0, {-0.0, 0.0, -0.0}}.normalized()), "neg-zero quaternion normalizes to identity");
    expect(isIdentity(Rotation{qnan, {0.0, 0.0, 0.0}}.normalized()), "NaN scalar normalizes to identity");
    expect(isIdentity(Rotation{1.0, {0.0, qnan, 0.0}}.normalized()), "NaN axis normalizes to identity");
    expect(isIdentity(Rotation{inf, {0.0, 0.0, 0.0}}.normalized()), "Inf scalar normalizes to identity");
    expect(isIdentity(Rotation{1.0, {0.0, 0.0, -inf}}.normalized()), "-Inf axis normalizes to identity");

    const double invSqrt2 = 1.0 / std::sqrt(2.0);
    const Rotation huge = Rotation{1.e200, {1.e200, 0.0, 0.0}}.normalized();
    expect(isUnit(huge) && std::abs(huge.scalar - invSqrt2) < 1.e-14 && std::abs(huge.axis.x - invSqrt2) < 1.e-14,
           "1e200 quaternion scales without overflow");

    const Rotation tiny = Rotation{1.e-200, {0.0, 1.e-200, 0.0}}.normalized();
    expect(isUnit(tiny) && std::abs(tiny.scalar - invSqrt2) < 1.e-14 && std::abs(tiny.axis.y - invSqrt2) < 1.e-14,
           "1e-200 quaternion scales without underflow");

    const Rotation subnormal = Rotation{0.0, {0.0, 0.0, denorm}}.normalized();
    expect(isUnit(subnormal) && subnormal.scalar == 0.0 && std::abs(subnormal.axis.z - 1.0) < 1.e-14,
           "subnormal quaternion scales without underflow");

    const Rotation regular = Rotation{2.0, {0.0, 0.0, 0.0}}.normalized();
    expect(isIdentity(regular), "regular scalar quaternion normalizes to identity");
}

void testExponentialGuards()
{
    const double qnan = std::numeric_limits<double>::quiet_NaN();
    const double inf = std::numeric_limits<double>::infinity();
    const double dblMax = std::numeric_limits<double>::max();

    expect(isIdentity(exponential({0.0, 0.0, 0.0})), "exponential zero returns identity");
    expect(isIdentity(exponential({qnan, 0.0, 0.0})), "exponential NaN x returns identity");
    expect(isIdentity(exponential({0.0, qnan, 0.0})), "exponential NaN y returns identity");
    expect(isIdentity(exponential({0.0, 0.0, inf})), "exponential +Inf z returns identity");
    expect(isIdentity(exponential({-inf, 0.0, 0.0})), "exponential -Inf x returns identity");

    const Rotation exp1e200 = exponential({1.e200, 0.0, 0.0});
    expect(isUnit(exp1e200), "exponential {1e200,0,0} returns finite unit quaternion");
    expect(exp1e200.axis.y == 0.0 && exp1e200.axis.z == 0.0, "exponential {1e200,0,0} keeps x-axis");

    const Rotation expDiag = exponential({1.e200, -1.e200, 1.e200});
    expect(isUnit(expDiag), "exponential {1e200,-1e200,1e200} returns finite unit quaternion");

    const Rotation expMax = exponential({dblMax, dblMax, dblMax});
    expect(isUnit(expMax), "exponential {DBL_MAX,DBL_MAX,DBL_MAX} returns finite unit quaternion");
}

void testExponentialPrecisionRegression()
{
    const double pi = std::acos(-1.0);
    const Rotation tiny = exponential({1.e-12, -2.e-12, 3.e-12});
    expect(isUnit(tiny, 1.e-15), "exponential 1e-12 unit");
    expect(std::abs(tiny.scalar - 1.0) < 1.e-15 && std::abs(tiny.axis.x - 0.5e-12) < 1.e-26 &&
               std::abs(tiny.axis.y + 1.e-12) < 1.e-26 && std::abs(tiny.axis.z - 1.5e-12) < 1.e-26,
           "exponential 1e-12 Taylor precision");

    const Rotation small = exponential({0.0, 1.e-6, 0.0});
    expect(isUnit(small, 1.e-15) && std::abs(small.scalar - std::cos(0.5e-6)) < 1.e-15 &&
               std::abs(small.axis.y - std::sin(0.5e-6)) < 1.e-15,
           "exponential 1e-6 precision");

    const Rotation sub = exponential({1.e-200, 0.0, 0.0});
    expect(isUnit(sub, 1.e-15) && sub.scalar == 1.0 && sub.axis.x == 0.5e-200,
           "exponential 1e-200 no underflow NaN");

    const Vector mid{0.35, -0.62, 0.48};
    const double angle = mid.norm();
    const Rotation got = exponential(mid);
    const Vector expectedAxis = mid * (std::sin(0.5 * angle) / angle);
    expect(isUnit(got, 1.e-14) && std::abs(got.scalar - std::cos(0.5 * angle)) < 1.e-14 &&
               (got.axis - expectedAxis).maxAbs() < 1.e-14,
           "exponential medium angle matches analytical formula");

    const Rotation halfTurn = exponential({pi, 0.0, 0.0});
    expect(isUnit(halfTurn, 1.e-14) && std::abs(halfTurn.scalar) < 1.e-14 &&
               std::abs(halfTurn.axis.x - 1.0) < 1.e-14,
           "exponential pi x-rotation");
}
} // namespace

int main()
{
    testAdvanceIsotropicExceptions();
    testNormalizedGuards();
    testExponentialGuards();
    testExponentialPrecisionRegression();
    if (failures != 0)
    {
        std::fprintf(stderr, "l161_rotation_test: %d failure(s)\n", failures);
        return 1;
    }
    std::printf("l161_rotation_test: ALL PASS\n");
    return 0;
}
