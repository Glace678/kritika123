// 【模块职责】验证 ContactFrame 在退化法线、非有限输入、极端瞬移速度和负质量下的安全不变量。
// 【上游入口与下游输出】直接引入 contact_frame.hpp，独立编译运行，断言全部通过后返回 0。
// 【线程模型与不变量】单线程确定性边界回归；禁止产生 NaN/Inf、破坏正交基或注入额外动能。
// 【安全修改指南（供人类与轻量 AI 阅读）】变更 contact_frame.hpp 后复跑本测试与 contact_check.cpp。
#include "contact_frame.hpp"
#include <cmath>
#include <iostream>
#include <limits>
#include <stdexcept>
#include <string>

namespace
{
void require(bool condition, const char *message)
{
    if (!condition)
    {
        throw std::runtime_error(std::string("ContactFrame guard failed: ") + message);
    }
}

double energy2(V v)
{
    const double x = double(v.x);
    const double y = double(v.y);
    const double z = double(v.z);
    return x * x + y * y + z * z;
}

void verifyOrthonormalBasis(const body::ContactFrame &frame, V expectedNormal, const char *label)
{
    require(finite(frame.across) && finite(frame.alongPlane), label);
    const double lenAcross = std::sqrt(body::dotDouble(frame.across, frame.across));
    const double lenAlong = std::sqrt(body::dotDouble(frame.alongPlane, frame.alongPlane));
    const double ortho = std::abs(body::dotDouble(frame.across, frame.alongPlane));
    const double dotN1 = std::abs(body::dotDouble(expectedNormal, frame.across));
    const double dotN2 = std::abs(body::dotDouble(expectedNormal, frame.alongPlane));
    require(std::abs(lenAcross - 1.0) < 1e-5, label);
    require(std::abs(lenAlong - 1.0) < 1e-5, label);
    require(ortho < 1e-5, label);
    require(dotN1 < 1e-5 && dotN2 < 1e-5, label);
}

void testDegenerateNormals()
{
    const float nanVal = std::numeric_limits<float>::quiet_NaN();
    const float infVal = std::numeric_limits<float>::infinity();
    const V up{0.f, 1.f, 0.f};

    verifyOrthonormalBasis(body::ContactFrame::from({0.f, 0.f, 0.f}), up, "from(0,0,0)");
    verifyOrthonormalBasis(body::ContactFrame::from({0.f, 1e20f, 0.f}), up, "from(0,1e20,0)");
    verifyOrthonormalBasis(body::ContactFrame::from({0.f, 1e-20f, 0.f}), up, "from(0,1e-20,0)");
    verifyOrthonormalBasis(body::ContactFrame::from({nanVal, 0.f, 0.f}), up, "from(NaN,0,0)");
    verifyOrthonormalBasis(body::ContactFrame::from({infVal, -infVal, nanVal}), up, "from(Inf,-Inf,NaN)");

    const V diag = body::safeUnitNormal({3.f, 4.f, 12.f});
    verifyOrthonormalBasis(body::ContactFrame::from({3e20f, 4e20f, 12e20f}), diag, "from(scaled 1e20)");
    verifyOrthonormalBasis(body::ContactFrame::from({3e-20f, 4e-20f, 12e-20f}), diag, "from(scaled 1e-20)");
}

void testNanVelocityAndStateHealing()
{
    const float nanVal = std::numeric_limits<float>::quiet_NaN();
    const float infVal = std::numeric_limits<float>::infinity();
    const V normal{0.f, 1.f, 0.f};
    const auto frame = body::ContactFrame::from(normal);

    float compression = 1.5f;
    V shear{0.25f, 0.f, -0.5f};
    const V delta = frame.update(normal, {nanVal, -1.f, 0.f}, 1.0, compression, shear);
    require(finite(delta) && delta.x == 0.f && delta.y == 0.f && delta.z == 0.f, "NaN velocity zero delta");
    require(compression == 1.5f && shear.x == 0.25f && shear.z == -0.5f, "NaN velocity preserves valid history");

    float badComp = nanVal;
    V badShear{infVal, nanVal, -infVal};
    const V healDelta = frame.update(normal, {nanVal, 0.f, 0.f}, 1.0, badComp, badShear);
    require(finite(healDelta) && healDelta.x == 0.f && healDelta.y == 0.f && healDelta.z == 0.f, "heal delta zero");
    require(badComp == 0.f && badShear.x == 0.f && badShear.y == 0.f && badShear.z == 0.f, "polluted state healed");

    V v{2.f, -1.f, 0.f};
    const double eBefore = energy2(v);
    const V nextDelta = frame.update(normal, v, 1.0, badComp, badShear);
    v += nextDelta;
    require(finite(nextDelta) && finite(v) && std::isfinite(badComp) && finite(badShear), "recovery after healing");
    require(energy2(v) <= eBefore, "recovery must not gain energy");
}

void testTeleportVelocityClamp()
{
    const V normal{0.f, 1.f, 0.f};
    const auto frame = body::ContactFrame::from(normal);

    const V cases[] = {
        {1e38f, -1e38f, 1e38f},
        {0.f, -1e38f, 0.f},
        {3e38f, -3e38f, 0.f},
    };
    const double masses[] = {1.0, 10.0};

    for (V initial : cases)
    {
        for (double mass : masses)
        {
            float compression = 0.f;
            V shear{0.f, 0.f, 0.f};
            const V delta = frame.update(normal, initial, mass, compression, shear);
            require(finite(delta) && std::isfinite(compression) && finite(shear), "1e38f output finite");
            const V nextV = initial + delta;
            require(finite(nextV), "1e38f post-impulse velocity finite");
            require(energy2(nextV) <= energy2(initial), "1e38f must not gain kinetic energy");
        }
    }
}

void testNonPositiveStepMass()
{
    const V normal{0.f, 1.f, 0.f};
    const auto frame = body::ContactFrame::from(normal);
    const double badMasses[] = {
        -1.0,
        0.0,
        std::numeric_limits<double>::quiet_NaN(),
        std::numeric_limits<double>::infinity(),
        -std::numeric_limits<double>::infinity(),
    };

    for (double mass : badMasses)
    {
        V v{3.f, -2.f, 4.f};
        float compression = 0.75f;
        V shear{0.1f, 0.f, -0.2f};
        const double eBefore = energy2(v);
        const V delta = frame.update(normal, v, mass, compression, shear);
        v += delta;
        require(finite(delta) && delta.x == 0.f && delta.y == 0.f && delta.z == 0.f, "invalid stepMass zero delta");
        require(compression == 0.75f && shear.x == 0.1f && shear.z == -0.2f, "invalid stepMass preserves history");
        require(energy2(v) <= eBefore, "invalid stepMass must not gain kinetic energy");
    }
}

void testNormalSlidingRegression()
{
    const V normal{0.f, 1.f, 0.f};
    const auto frame = body::ContactFrame::from(normal);
    V velocity{6.125f, -9.81f / 120.f, 0.f};
    float compression = 0.f;
    V shear{0.f, 0.f, 0.f};
    const double eBefore = energy2(velocity);
    for (int pass = 0; pass < 8; ++pass)
    {
        velocity += frame.update(normal, velocity, 1.0, compression, shear);
    }
    require(finite(velocity) && std::isfinite(compression) && finite(shear), "normal slide finite");
    require(compression > 0.f, "normal slide positive compression");
    require(velocity.x > 0.f && velocity.x < 6.125f, "normal slide friction slows tangential speed");
    require(energy2(velocity) < eBefore, "normal slide dissipates energy");
}
} // namespace

int main()
{
    testDegenerateNormals();
    testNanVelocityAndStateHealing();
    testTeleportVelocityClamp();
    testNonPositiveStepMass();
    testNormalSlidingRegression();
    std::cout << "l160_simd_determinism_test: PASS\n";
    return 0;
}
