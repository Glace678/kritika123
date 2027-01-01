// 【模块职责】验证 contact.hpp 的双静态刚体松弛除零守卫、滑速防溢出与库仑锥极端输入保护。
// 【上游入口与下游输出】独立 C++20 回归入口，直接调用 Mobility::relaxation、slipSpeed、projectCone 与 contactSweep。
// 【线程模型与不变量】纯内存无状态单元测试；输出冲量必须恒有限且满足 slipSpeed <= mu * normal。
// 【安全修改指南（供人类与轻量 AI 阅读）】修改接触投影后保持双静态、1e200、次正规数、NaN/Inf 及常规动态对照全通过。
#include "contact.hpp"
#include <cmath>
#include <cstdio>
#include <cstring>
#include <limits>

namespace
{
using zenith::physics::ContactVector;
using zenith::physics::Mobility;
using zenith::physics::contactSweep;
using zenith::physics::projectCone;

int failures = 0;

void expect(bool condition, const char *label)
{
    if (!condition)
    {
        std::fprintf(stderr, "FAIL: %s\n", label);
        ++failures;
    }
}

bool isFinite(ContactVector v)
{
    return std::isfinite(v.normal) && std::isfinite(v.across) && std::isfinite(v.along);
}

bool sameBits(double a, double b)
{
    return std::memcmp(&a, &b, sizeof(double)) == 0;
}

bool sameBitsVec(ContactVector a, ContactVector b)
{
    return sameBits(a.normal, b.normal) && sameBits(a.across, b.across) && sameBits(a.along, b.along);
}

bool inCoulombCone(ContactVector v, double mu)
{
    if (!isFinite(v) || v.normal < 0.0)
    {
        return false;
    }
    const double slip = v.slipSpeed();
    if (!std::isfinite(slip))
    {
        return false;
    }
    if (mu == 0.0)
    {
        return slip == 0.0;
    }
    if (mu > 1.0)
    {
        return slip * (1.0 / mu) <= v.normal * (1.0 + 1.e-12) + 1.e-300;
    }
    return slip <= mu * v.normal * (1.0 + 1.e-12) + 1.e-300;
}

// 修改前的参考公式，仅用于常规动态刚体逐比特等价验证。
ContactVector referenceProjectCone(ContactVector trial, double mu)
{
    const double tangent = std::sqrt(trial.across * trial.across + trial.along * trial.along);
    if (tangent <= mu * trial.normal)
    {
        return trial;
    }
    if (mu * tangent <= -trial.normal)
    {
        return {};
    }
    const double compression = (trial.normal + mu * tangent) / (1.0 + mu * mu);
    const double scale = mu * compression / tangent;
    return {compression, scale * trial.across, scale * trial.along};
}

ContactVector referenceContactSweep(ContactVector relative, ContactVector prior, double relaxation, double mu)
{
    const double slip = std::sqrt(relative.across * relative.across + relative.along * relative.along);
    const double corrected = relative.normal + mu * slip;
    const ContactVector trial{
        prior.normal - relaxation * corrected,
        prior.across - relaxation * relative.across,
        prior.along - relaxation * relative.along,
    };
    return referenceProjectCone(trial, mu);
}

void testDualStaticAndDegenerateMobility()
{
    Mobility empty{};
    expect(empty.relaxation() == 0.0, "empty Mobility relaxation == 0.0");

    Mobility dualStatic{};
    dualStatic.add(0.0, 0.0, {1.0, 2.0, 3.0});
    dualStatic.add(0.0, 0.0, {-0.5, 0.25, 4.0});
    const double rel = dualStatic.relaxation();
    expect(rel == 0.0, "dual static Mobility relaxation == 0.0");

    const ContactVector sweepRes = contactSweep({-2.0, 3.0, -4.0}, {1.0, 0.2, -0.1}, rel, 0.55);
    expect(isFinite(sweepRes), "contactSweep finite with dual static relaxation");
    expect(inCoulombCone(sweepRes, 0.55), "contactSweep in cone with dual static relaxation");

    Mobility subnormal{};
    subnormal.block[0][0] = 1.e-320;
    expect(subnormal.relaxation() == 0.0, "subnormal upper overflow returns 0.0");

    Mobility nanBlock{};
    nanBlock.add(1.0, 0.5, {0.1, 0.2, 0.3});
    nanBlock.block[1][2] = std::numeric_limits<double>::quiet_NaN();
    expect(nanBlock.relaxation() == 0.0, "NaN-polluted Mobility returns 0.0");

    Mobility infBlock{};
    infBlock.block[2][2] = std::numeric_limits<double>::infinity();
    expect(infBlock.relaxation() == 0.0, "Inf-polluted Mobility returns 0.0");

    Mobility sumOverflow{};
    const double huge = 0.8 * std::numeric_limits<double>::max();
    sumOverflow.block[0][0] = huge;
    sumOverflow.block[0][1] = huge;
    expect(sumOverflow.relaxation() == 0.0, "row sum overflow Mobility returns 0.0");
}

void testLargeScaleSlipAndConeInv05()
{
    const ContactVector hugeVel{1.e200, 3.e200, 4.e200};
    const double slip = hugeVel.slipSpeed();
    expect(std::isfinite(slip), "1e200 slipSpeed finite");
    expect(std::abs(slip - 5.e200) <= 1.e186, "1e200 slipSpeed accurate (~5e200)");

    const ContactVector cone1 = projectCone(hugeVel, 0.5);
    expect(isFinite(cone1), "INV-05 projectCone 1e200 finite");
    expect(inCoulombCone(cone1, 0.5), "INV-05 projectCone 1e200 in cone");

    const ContactVector cone2 = projectCone({1.e200, 2.e200, 0.0}, 1.0);
    expect(isFinite(cone2), "projectCone {1e200, 2e200, 0} finite");
    expect(std::abs(cone2.normal - 1.5e200) <= 1.e186, "projectCone {1e200, 2e200, 0} normal");
    expect(std::abs(cone2.across - 1.5e200) <= 1.e186, "projectCone {1e200, 2e200, 0} across");

    const ContactVector coneHugeMu = projectCone({-1.0, 2.0, 0.0}, 1.e200);
    expect(isFinite(coneHugeMu), "projectCone mu=1e200 finite");
    expect(inCoulombCone(coneHugeMu, 1.e200), "projectCone mu=1e200 in cone");

    const ContactVector nearMax = projectCone({1.5e308, 1.5e308, 1.5e308}, 0.5);
    expect(isFinite(nearMax), "projectCone near DBL_MAX finite");
    expect(inCoulombCone(nearMax, 0.5), "projectCone near DBL_MAX in cone");

    const ContactVector sweepHuge = contactSweep({-1.e200, 3.e200, 4.e200}, {0.0, 0.0, 0.0}, 1.0, 0.5);
    expect(isFinite(sweepHuge), "contactSweep 1e200 finite");
    expect(inCoulombCone(sweepHuge, 0.5), "contactSweep 1e200 in cone");
}

void testEdgeCasesAndNonFiniteInputs()
{
    const double qnan = std::numeric_limits<double>::quiet_NaN();
    const double inf = std::numeric_limits<double>::infinity();

    // mu == 0 frictionless projection
    const ContactVector fPos = projectCone({5.0, 3.0, -4.0}, 0.0);
    expect(fPos.normal == 5.0 && fPos.across == 0.0 && fPos.along == 0.0, "mu==0 positive normal");
    const ContactVector fNeg = projectCone({-5.0, 3.0, -4.0}, 0.0);
    expect(fNeg.normal == 0.0 && fNeg.across == 0.0 && fNeg.along == 0.0, "mu==0 negative normal");

    // tangent == 0 static contact
    const ContactVector tPos = projectCone({4.0, 0.0, 0.0}, 0.55);
    expect(tPos.normal == 4.0 && tPos.across == 0.0 && tPos.along == 0.0, "tangent==0 positive normal");
    const ContactVector tNeg = projectCone({-4.0, 0.0, 0.0}, 0.55);
    expect(tNeg.normal == 0.0 && tNeg.across == 0.0 && tNeg.along == 0.0, "tangent==0 negative normal");

    // negative normal in polar cone
    const ContactVector polar = projectCone({-10.0, 3.0, 4.0}, 0.5);
    expect(polar.normal == 0.0 && polar.across == 0.0 && polar.along == 0.0, "polar cone returns zero");

    // subnormal impulse
    const ContactVector sub = projectCone({1.e-315, 2.e-315, 0.0}, 1.0);
    expect(isFinite(sub) && sub.normal > 0.0 && sub.across > 0.0, "subnormal impulse preserved");

    // negative mu and non-finite inputs
    expect(sameBitsVec(projectCone({1.0, 2.0, 3.0}, -0.1), {0.0, 0.0, 0.0}), "negative mu returns zero");
    expect(sameBitsVec(projectCone({qnan, 2.0, 3.0}, 0.5), {0.0, 0.0, 0.0}), "NaN normal returns zero");
    expect(sameBitsVec(projectCone({1.0, inf, 3.0}, 0.5), {0.0, 0.0, 0.0}), "Inf across returns zero");
    expect(sameBitsVec(projectCone({1.0, 2.0, -inf}, 0.5), {0.0, 0.0, 0.0}), "-Inf along returns zero");
    expect(sameBitsVec(projectCone({1.0, 2.0, 3.0}, qnan), {0.0, 0.0, 0.0}), "NaN mu returns zero");
    expect(sameBitsVec(projectCone({1.0, 2.0, 3.0}, inf), {0.0, 0.0, 0.0}), "Inf mu returns zero");
    expect(sameBitsVec(contactSweep({qnan, 0.0, 0.0}, {1.0, 0.0, 0.0}, 1.0, 0.5), {0.0, 0.0, 0.0}),
           "contactSweep NaN relative returns zero");
    expect(sameBitsVec(contactSweep({0.0, 0.0, 0.0}, {1.0, 0.0, 0.0}, inf, 0.5), {0.0, 0.0, 0.0}),
           "contactSweep Inf relaxation returns zero");
}

void testDynamicBitExactEquivalence()
{
    Mobility dynamic{};
    dynamic.add(0.5, 0.25, {0.25, -0.5, 0.25});
    dynamic.add(0.5, 0.25, {-0.25, 0.5, 0.0});
    const double rel = dynamic.relaxation();
    expect(std::isfinite(rel) && rel > 0.0, "dynamic Mobility relaxation positive");

    // 精确勾股数输入，std::hypot 与 std::sqrt(a*a+b*b) 逐比特一致，验证常规路径无数值漂移。
    const ContactVector relVels[]{
        {-1.0, 3.0, 4.0},
        {-2.5, 0.0, 6.0},
        {0.25, -6.0, 8.0},
        {-0.5, 5.0, 12.0},
    };
    const ContactVector priors[]{
        {0.0, 0.0, 0.0},
        {2.0, 0.5, -0.25},
        {4.0, -1.5, 2.0},
        {0.5, 0.0, 0.0},
    };
    for (int i = 0; i < 4; ++i)
    {
        const ContactVector actual = contactSweep(relVels[i], priors[i], rel, 0.5);
        const ContactVector expected = referenceContactSweep(relVels[i], priors[i], rel, 0.5);
        expect(sameBitsVec(actual, expected), "dynamic contactSweep bit-exact with reference");
    }
}
} // namespace

int main()
{
    testDualStaticAndDegenerateMobility();
    testLargeScaleSlipAndConeInv05();
    testEdgeCasesAndNonFiniteInputs();
    testDynamicBitExactEquivalence();
    if (failures != 0)
    {
        std::fprintf(stderr, "l161_contact_test: %d failure(s)\n", failures);
        return 1;
    }
    std::printf("l161_contact_test: ALL PASS\n");
    return 0;
}
