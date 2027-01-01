// 【模块职责】在 ASan/UBSan 下验证受击震屏能量衰减包络的防眩晕红线与极端输入稳定性。
// 【上游入口与下游输出】独立可执行程序，覆盖单击响应、60/240Hz 百连击、同帧突发、共振与 1e8 冲击。
// 【线程模型与不变量】单线程确定性验证；任意断言失败返回非零退出码，禁止吞错。
// 【安全修改指南（供人类与轻量 AI 阅读）】新增或放宽红线前须与相机防眩晕契约核对一致。
#include "l168_hit_shake_envelope.hpp"

#include <cmath>
#include <cstdio>
#include <limits>
#include <numbers>

namespace
{
using zenith::cinema::HitShakeConfig;
using zenith::cinema::HitShakeEnvelope;
using zenith::cinema::HitShakeOutput;

struct PeakStats
{
    double max_arm = 0.0;
    double max_pitch = 0.0;
    double max_fov = 0.0;
    double max_rate = 0.0;
    double max_energy = 0.0;

    void observe(const HitShakeOutput &out)
    {
        max_arm = std::max(max_arm, std::abs(out.arm_offset));
        max_pitch = std::max(max_pitch, std::abs(out.pitch_offset));
        max_fov = std::max(max_fov, std::abs(out.fov_offset));
        max_rate = std::max(max_rate, std::abs(out.angular_rate));
        max_energy = std::max(max_energy, out.energy);
    }
};

bool checkRedlines(const char *tag, const PeakStats &stats, const HitShakeConfig &cfg)
{
    std::printf("[%s] max|arm|=%.5f m, max|pitch|=%.5f rad, max|fov|=%.5f rad, "
                "max|rate|=%.5f rad/s, max_energy=%.4f\n",
                tag, stats.max_arm, stats.max_pitch, stats.max_fov,
                stats.max_rate, stats.max_energy);
    if (stats.max_arm > cfg.max_arm_offset || stats.max_pitch > cfg.max_pitch_offset
        || stats.max_fov > cfg.max_fov_offset || stats.max_rate > cfg.max_angular_rate)
    {
        std::fprintf(stderr, "FAIL [%s]: redline exceeded\n", tag);
        return false;
    }
    return true;
}

bool checkSettled(const char *tag, HitShakeEnvelope &env, double dt, int steps)
{
    for (int i = 0; i < steps; ++i)
    {
        if (!env.step(dt) || !env.isFinite())
        {
            std::fprintf(stderr, "FAIL [%s]: non-finite during settle\n", tag);
            return false;
        }
    }
    const HitShakeOutput &out = env.output();
    const bool settled = std::abs(out.arm_offset) < 1.e-4 && std::abs(out.pitch_offset) < 1.e-4
        && std::abs(out.fov_offset) < 1.e-4 && std::abs(out.angular_rate) < 1.e-3
        && out.energy < 1.e-2;
    if (!settled)
    {
        std::fprintf(stderr, "FAIL [%s]: failed to decay to zero (arm=%.6f pitch=%.6f fov=%.6f)\n",
                     tag, out.arm_offset, out.pitch_offset, out.fov_offset);
        return false;
    }
    return true;
}

bool testSingleHitResponsiveness()
{
    HitShakeEnvelope light;
    if (!light.inject(1.5, -0.8, 1.2) || !light.step(1.0 / 60.0))
    {
        return false;
    }
    const HitShakeOutput light_first = light.output();
    if (!(std::abs(light_first.arm_offset) > 0.01 && std::abs(light_first.fov_offset) > 0.008))
    {
        std::fprintf(stderr, "FAIL [single_light]: weak first-frame response\n");
        return false;
    }

    HitShakeEnvelope heavy;
    if (!heavy.inject(5.4, -2.8, 4.0) || !heavy.step(1.0 / 60.0))
    {
        return false;
    }
    const HitShakeOutput heavy_first = heavy.output();
    if (!(std::abs(heavy_first.arm_offset) > std::abs(light_first.arm_offset)
          && std::abs(heavy_first.fov_offset) > std::abs(light_first.fov_offset)))
    {
        std::fprintf(stderr, "FAIL [single_heavy]: heavy hit did not exceed light hit\n");
        return false;
    }
    PeakStats stats;
    stats.observe(heavy_first);
    if (!checkRedlines("single_heavy_first_frame", stats, heavy.config()))
    {
        return false;
    }
    return checkSettled("single_heavy", heavy, 1.0 / 60.0, 120);
}

bool testComboAtRate(const char *tag, double hz)
{
    HitShakeEnvelope env;
    PeakStats stats;
    const double dt = 1.0 / hz;
    for (int i = 0; i < 100; ++i)
    {
        if (!env.inject(5.4, -2.8, 4.2) || !env.step(dt) || !env.isFinite())
        {
            std::fprintf(stderr, "FAIL [%s]: step failed at hit %d\n", tag, i);
            return false;
        }
        stats.observe(env.output());
    }
    if (!checkRedlines(tag, stats, env.config()))
    {
        return false;
    }
    return checkSettled(tag, env, dt, static_cast<int>(hz * 2.5));
}

bool testSameFrameBurst(const char *tag, double hz)
{
    HitShakeEnvelope env;
    PeakStats stats;
    const double dt = 1.0 / hz;
    for (int i = 0; i < 100; ++i)
    {
        if (!env.inject(5.4, -2.8, 4.2) || !env.isFinite())
        {
            std::fprintf(stderr, "FAIL [%s]: inject failed at burst %d\n", tag, i);
            return false;
        }
    }
    const int settle_frames = static_cast<int>(hz * 2.5);
    for (int i = 0; i < settle_frames; ++i)
    {
        if (!env.step(dt) || !env.isFinite())
        {
            std::fprintf(stderr, "FAIL [%s]: step failed at frame %d\n", tag, i);
            return false;
        }
        stats.observe(env.output());
    }
    if (!checkRedlines(tag, stats, env.config()))
    {
        return false;
    }
    return checkSettled(tag, env, dt, static_cast<int>(hz * 0.5));
}

bool testResonanceExcitation()
{
    HitShakeEnvelope env;
    PeakStats stats;
    const HitShakeConfig &cfg = env.config();
    const double wd = cfg.omega * std::sqrt(1.0 - cfg.zeta * cfg.zeta);
    const double half_period = std::numbers::pi / wd;
    const double dt = 1.0 / 240.0;
    double timer = 0.0;
    double sign = 1.0;

    for (int frame = 0; frame < 4800; ++frame)
    {
        if (timer >= half_period)
        {
            timer -= half_period;
            sign = -sign;
            if (!env.inject(6.0 * sign, 3.0 * sign, 5.0 * sign))
            {
                return false;
            }
        }
        if (!env.step(dt) || !env.isFinite())
        {
            return false;
        }
        stats.observe(env.output());
        timer += dt;
    }
    if (!checkRedlines("resonance_240hz", stats, cfg))
    {
        return false;
    }
    return checkSettled("resonance_240hz", env, dt, 600);
}

bool testExtremeKick1e8()
{
    HitShakeEnvelope env;
    PeakStats stats;
    const double dt = 1.0 / 240.0;
    if (!env.inject(1.e8, -1.e8, 1.e8) || !env.isFinite())
    {
        std::fprintf(stderr, "FAIL [extreme_1e8]: positive burst corrupted state\n");
        return false;
    }
    for (int i = 0; i < 60; ++i)
    {
        if (!env.step(dt) || !env.isFinite())
        {
            return false;
        }
        stats.observe(env.output());
    }
    if (!env.inject(-1.e8, 1.e8, -1.e8) || !env.isFinite())
    {
        std::fprintf(stderr, "FAIL [extreme_1e8]: negative burst corrupted state\n");
        return false;
    }
    for (int i = 0; i < 600; ++i)
    {
        if (!env.step(dt) || !env.isFinite())
        {
            return false;
        }
        stats.observe(env.output());
    }
    if (!checkRedlines("extreme_1e8", stats, env.config()))
    {
        return false;
    }
    return checkSettled("extreme_1e8", env, dt, 120);
}

bool testNonFiniteAndGuardHelpers()
{
    HitShakeEnvelope env;
    if (!env.inject(2.0, -1.0, 1.5) || !env.step(1.0 / 60.0))
    {
        return false;
    }
    const HitShakeOutput snap = env.output();
    const double nan = std::numeric_limits<double>::quiet_NaN();
    const double inf = std::numeric_limits<double>::infinity();

    if (env.inject(nan, 0.0, 0.0) || env.inject(0.0, inf, 0.0) || env.inject(0.0, 0.0, -inf))
    {
        std::fprintf(stderr, "FAIL [non_finite]: inject accepted non-finite input\n");
        return false;
    }
    if (env.step(0.0) || env.step(-0.01) || env.step(nan) || env.step(inf) || env.step(2.0))
    {
        std::fprintf(stderr, "FAIL [non_finite]: step accepted invalid dt\n");
        return false;
    }
    const HitShakeOutput after = env.output();
    if (after.arm_offset != snap.arm_offset || after.pitch_offset != snap.pitch_offset
        || after.fov_offset != snap.fov_offset || after.energy != snap.energy)
    {
        std::fprintf(stderr, "FAIL [non_finite]: rejected calls mutated state\n");
        return false;
    }
    const double safe_hi = env.composeSafePitch(1.49);
    const double safe_lo = env.composeSafePitch(-1.49);
    const double safe_arm = env.composeSafeArm(0.29);
    if (std::abs(safe_hi) > zenith::cinema::kHitShakeMaxAbsolutePitch
        || std::abs(safe_lo) > zenith::cinema::kHitShakeMaxAbsolutePitch
        || safe_arm < zenith::cinema::kHitShakeSpringArmClearance)
    {
        std::fprintf(stderr, "FAIL [guard_helpers]: pitch/arm composition violated redline\n");
        return false;
    }
    HitShakeConfig bad_cfg;
    bad_cfg.max_fov_offset = -1.0;
    bad_cfg.zeta = 1.5;
    HitShakeEnvelope fallback(bad_cfg);
    if (!fallback.config().valid() || fallback.config().max_fov_offset != 0.15)
    {
        std::fprintf(stderr, "FAIL [config_fallback]: invalid config was not sanitized\n");
        return false;
    }
    return true;
}

bool testWallClearanceUpperBound()
{
    HitShakeEnvelope env;
    if (!env.inject(5.4, 0.0, 0.0) || !env.step(1.0 / 60.0) || env.output().arm_offset <= 0.0)
    {
        std::fprintf(stderr, "FAIL [wall_clearance]: expected positive arm offset\n");
        return false;
    }
    const double wall_arm = env.composeSafeArm(0.80, 0.28, 0.80);
    if (wall_arm > 0.80 || wall_arm < 0.28)
    {
        std::fprintf(stderr, "FAIL [wall_clearance]: wall arm %.6f out of [0.28, 0.80]\n",
                     wall_arm);
        return false;
    }
    const double narrow_arm = env.composeSafeArm(0.20, 0.28, 0.20);
    if (narrow_arm > 0.20 || narrow_arm < 0.0)
    {
        std::fprintf(stderr, "FAIL [wall_clearance]: narrow corner arm %.6f > 0.20\n", narrow_arm);
        return false;
    }
    const double nan = std::numeric_limits<double>::quiet_NaN();
    const double neg_inf = -std::numeric_limits<double>::infinity();
    if (env.composeSafeArm(0.80, 0.28, nan) != 0.28
        || env.composeSafeArm(0.80, 0.28, neg_inf) != 0.28
        || env.composeSafeArm(0.80, 0.28, -0.5) != 0.28)
    {
        std::fprintf(stderr, "FAIL [wall_clearance]: invalid max_clearance did not fall back\n");
        return false;
    }
    return true;
}

bool testTinyAndSubnormalDtRateLimit()
{
    HitShakeEnvelope env;
    if (!env.inject(0.0, 1.e-4, 0.0) || !env.step(1.e-9))
    {
        return false;
    }
    const double headroom = 1.0 - env.energy();
    const double cap = env.config().max_angular_rate;
    const double cancel_kick = cap * std::atanh(-env.pitchState().vel / (headroom * cap));
    if (!env.inject(0.0, cancel_kick, 0.0))
    {
        return false;
    }
    const double pos_before = std::abs(env.pitchState().pos);
    const double vel_before = std::abs(env.pitchState().vel);
    if (!(pos_before > 0.0 && pos_before < zenith::cinema::kHitShakeSettleEpsilon
          && vel_before < zenith::cinema::kHitShakeSettleEpsilon))
    {
        std::fprintf(stderr, "FAIL [tiny_dt]: failed to construct sub-epsilon pitch state\n");
        return false;
    }
    for (const double tiny_dt : {1.e-15, 1.e-310})
    {
        if (!env.step(tiny_dt) || !env.isFinite()
            || std::abs(env.output().angular_rate) > env.config().max_angular_rate)
        {
            std::fprintf(stderr, "FAIL [tiny_dt]: dt=%.3e rate=%.6f finite=%d\n", tiny_dt,
                         env.output().angular_rate, env.isFinite() ? 1 : 0);
            return false;
        }
    }
    return true;
}

bool testExtremeConfigBoundsFallback()
{
    HitShakeConfig extreme_omega;
    extreme_omega.omega = 1.e200;
    HitShakeEnvelope env(extreme_omega);
    if (!env.config().valid() || env.config().omega != 38.0
        || !env.inject(5.4, -2.8, 4.0) || !env.step(1.0 / 60.0) || !env.isFinite())
    {
        std::fprintf(stderr, "FAIL [extreme_omega]: omega=1e200 fallback or step failed\n");
        return false;
    }
    HitShakeConfig huge_dt;
    huge_dt.max_dt = 1.e10;
    HitShakeConfig huge_arm;
    huge_arm.max_arm_offset = 1.e10;
    HitShakeConfig huge_rate;
    huge_rate.max_angular_rate = 1.e10;
    if (huge_dt.valid() || huge_arm.valid() || huge_rate.valid())
    {
        std::fprintf(stderr, "FAIL [config_bounds]: extreme upper-bound config was accepted\n");
        return false;
    }
    zenith::cinema::HitShakeChannel ch{0.05, 1.0};
    ch.advanceAnalytical(1.e-310, 38.0, 0.58);
    ch.advanceAnalytical(1.0 / 60.0, 1.e200, 0.58);
    if (!ch.isFinite())
    {
        std::fprintf(stderr, "FAIL [channel_guard]: advanceAnalytical produced non-finite\n");
        return false;
    }
    return true;
}
} // namespace

int main()
{
    const bool ok = testSingleHitResponsiveness()
        && testComboAtRate("combo_60hz_100", 60.0)
        && testComboAtRate("combo_240hz_100", 240.0)
        && testSameFrameBurst("same_frame_100_60hz", 60.0)
        && testSameFrameBurst("same_frame_100_240hz", 240.0)
        && testResonanceExcitation()
        && testExtremeKick1e8()
        && testNonFiniteAndGuardHelpers()
        && testWallClearanceUpperBound()
        && testTinyAndSubnormalDtRateLimit()
        && testExtremeConfigBoundsFallback();
    if (!ok)
    {
        return 1;
    }
    std::printf("ALL L168 HIT SHAKE ENVELOPE CHECKS PASSED\n");
    return 0;
}
