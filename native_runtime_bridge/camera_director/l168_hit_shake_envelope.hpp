// 【模块职责】实现受击震屏能量衰减包络与防眩晕安全限幅，提供帧率无关软饱和弹簧响应。
// 【上游入口与下游输出】上游注入臂长/俯仰/FOV 冲击，步进输出受限偏移、俯仰角速率与归一化能量。
// 【线程模型与不变量】单实例无共享全局状态；拒绝非有限输入，内部态与输出始终满足防眩晕与万向节红线。
// 【安全修改指南（供人类与轻量 AI 阅读）】改红线参数须重跑 l168_hit_shake_verify ASan/UBSan 回归。
#pragma once

#include <algorithm>
#include <cmath>
#include <limits>
#include <numbers>

namespace zenith::cinema
{
constexpr double kHitShakeMaxAbsolutePitch = 1.5;
constexpr double kHitShakeSpringArmClearance = 0.28;
constexpr double kHitShakeSettleEpsilon = 1.e-12;
constexpr double kHitShakePeakVelocityFactor = 1.45;
constexpr double kHitShakeRateRoundingGuard = 1.0 - 1.e-12;
constexpr double kHitShakeMaxArmOffset = 2.0;
constexpr double kHitShakeMaxPitchOffset = kHitShakeMaxAbsolutePitch;
constexpr double kHitShakeMaxFovOffset = 1.0;
constexpr double kHitShakeMaxAngularRate = 100.0;
constexpr double kHitShakeMaxHalfLife = 60.0;
constexpr double kHitShakeMaxOmega = 1000.0;
constexpr double kHitShakeMaxDt = 10.0;

struct HitShakeConfig
{
    double max_arm_offset = 0.16;
    double max_pitch_offset = 0.08;
    double max_fov_offset = 0.15;
    double max_angular_rate = 3.0;
    double energy_half_life = 0.18;
    double omega = 38.0;
    double zeta = 0.58;
    double max_dt = 1.0;

    bool valid() const
    {
        const bool bounds = std::isfinite(max_arm_offset) && max_arm_offset > 0.0
            && max_arm_offset <= kHitShakeMaxArmOffset && std::isfinite(max_pitch_offset)
            && max_pitch_offset > 0.0 && max_pitch_offset <= kHitShakeMaxPitchOffset
            && std::isfinite(max_fov_offset) && max_fov_offset > 0.0
            && max_fov_offset <= kHitShakeMaxFovOffset;
        const bool dynamics = std::isfinite(max_angular_rate) && max_angular_rate > 0.0
            && max_angular_rate <= kHitShakeMaxAngularRate && std::isfinite(energy_half_life)
            && energy_half_life > 0.0 && energy_half_life <= kHitShakeMaxHalfLife
            && std::isfinite(omega) && omega > 0.0 && omega <= kHitShakeMaxOmega;
        const bool damping = std::isfinite(zeta) && zeta > 0.0 && zeta < 1.0
            && std::isfinite(max_dt) && max_dt > 0.0 && max_dt <= kHitShakeMaxDt;
        if (!(bounds && dynamics && damping))
        {
            return false;
        }
        const double wd = omega * std::sqrt(1.0 - zeta * zeta);
        const double arm_cap = max_arm_offset * omega * kHitShakePeakVelocityFactor;
        const double fov_cap = max_fov_offset * omega * kHitShakePeakVelocityFactor;
        return std::isfinite(wd) && wd > 0.0 && std::isfinite(arm_cap) && arm_cap > 0.0
            && std::isfinite(fov_cap) && fov_cap > 0.0;
    }
};

struct HitShakeOutput
{
    double arm_offset = 0.0;
    double pitch_offset = 0.0;
    double fov_offset = 0.0;
    double angular_rate = 0.0;
    double energy = 0.0;
};

struct HitShakeChannel
{
    double pos = 0.0;
    double vel = 0.0;

    void advanceAnalytical(double dt, double omega, double zeta)
    {
        if (!std::isfinite(dt) || dt <= 0.0 || !std::isfinite(omega) || omega <= 0.0
            || !std::isfinite(zeta) || zeta <= 0.0 || zeta >= 1.0)
        {
            return;
        }
        const double decay = omega * zeta;
        const double wd = omega * std::sqrt(1.0 - zeta * zeta);
        if (!std::isfinite(decay) || !std::isfinite(wd) || wd <= 0.0)
        {
            return;
        }
        const double env = std::exp(-decay * dt);
        const double cosine = env * std::cos(wd * dt);
        const double sine = env * std::sin(wd * dt) / wd;
        const double start_pos = pos;
        const double start_vel = vel;
        const double phase = start_vel + decay * start_pos;
        const double delta = decay * start_vel + omega * omega * start_pos;
        const double next_pos = cosine * start_pos + sine * phase;
        const double next_vel = cosine * start_vel - sine * delta;
        if (std::isfinite(next_pos) && std::isfinite(next_vel))
        {
            pos = next_pos;
            vel = next_vel;
        }
        else
        {
            pos = 0.0;
            vel = 0.0;
        }
    }

    void clampState(double max_pos, double max_vel)
    {
        if (pos > max_pos)
        {
            pos = max_pos;
            if (vel > 0.0)
            {
                vel = 0.0;
            }
        }
        else if (pos < -max_pos)
        {
            pos = -max_pos;
            if (vel < 0.0)
            {
                vel = 0.0;
            }
        }
        vel = std::clamp(vel, -max_vel, max_vel);
    }

    void settleIfTiny()
    {
        if (std::abs(pos) < kHitShakeSettleEpsilon && std::abs(vel) < kHitShakeSettleEpsilon)
        {
            pos = 0.0;
            vel = 0.0;
        }
    }

    bool isFinite() const
    {
        return std::isfinite(pos) && std::isfinite(vel);
    }
};

class HitShakeEnvelope
{
  public:
    explicit HitShakeEnvelope(const HitShakeConfig &config = HitShakeConfig{})
        : config_(config.valid() ? config : HitShakeConfig{})
    {
    }

    const HitShakeConfig &config() const
    {
        return config_;
    }

    double energy() const
    {
        return energy_;
    }

    const HitShakeOutput &output() const
    {
        return output_;
    }

    const HitShakeChannel &armState() const
    {
        return arm_;
    }

    const HitShakeChannel &pitchState() const
    {
        return pitch_;
    }

    const HitShakeChannel &fovState() const
    {
        return fov_;
    }

    void reset()
    {
        energy_ = 0.0;
        arm_ = {};
        pitch_ = {};
        fov_ = {};
        output_ = {};
    }

    bool isFinite() const
    {
        return std::isfinite(energy_) && arm_.isFinite() && pitch_.isFinite() && fov_.isFinite()
            && std::isfinite(output_.arm_offset) && std::isfinite(output_.pitch_offset)
            && std::isfinite(output_.fov_offset) && std::isfinite(output_.angular_rate)
            && std::isfinite(output_.energy);
    }

    bool inject(double arm_kick, double pitch_kick, double fov_kick)
    {
        if (!std::isfinite(arm_kick) || !std::isfinite(pitch_kick) || !std::isfinite(fov_kick))
        {
            return false;
        }
        const double arm_cap = channelVelCap(config_.max_arm_offset);
        const double pitch_cap = config_.max_angular_rate;
        const double fov_cap = channelVelCap(config_.max_fov_offset);
        const double norm = std::max({std::abs(arm_kick) / arm_cap,
                                      std::abs(pitch_kick) / pitch_cap,
                                      std::abs(fov_kick) / fov_cap});
        if (norm == 0.0)
        {
            return true;
        }
        const double headroom = std::clamp(1.0 - energy_, 0.0, 1.0);
        const double delta_energy = std::tanh(norm);
        energy_ = std::clamp(energy_ + headroom * delta_energy, 0.0, 1.0);
        arm_.vel = std::clamp(arm_.vel + softKick(arm_kick, arm_cap, headroom), -arm_cap, arm_cap);
        pitch_.vel = std::clamp(pitch_.vel + softKick(pitch_kick, pitch_cap, headroom),
                                -pitch_cap, pitch_cap);
        fov_.vel = std::clamp(fov_.vel + softKick(fov_kick, fov_cap, headroom), -fov_cap, fov_cap);
        output_.energy = energy_;
        return true;
    }

    bool step(double dt)
    {
        if (!std::isfinite(dt) || dt <= 0.0 || dt > config_.max_dt)
        {
            return false;
        }
        const double prev_pitch = pitch_.pos;
        const double energy_decay = std::exp(-std::numbers::ln2 * dt / config_.energy_half_life);
        energy_ *= energy_decay;
        if (energy_ < kHitShakeSettleEpsilon)
        {
            energy_ = 0.0;
        }

        const double arm_cap = channelVelCap(config_.max_arm_offset);
        const double fov_cap = channelVelCap(config_.max_fov_offset);
        arm_.advanceAnalytical(dt, config_.omega, config_.zeta);
        arm_.clampState(config_.max_arm_offset, arm_cap);
        arm_.settleIfTiny();

        fov_.advanceAnalytical(dt, config_.omega, config_.zeta);
        fov_.clampState(config_.max_fov_offset, fov_cap);
        fov_.settleIfTiny();

        stepPitchWithRateLimit(dt, prev_pitch);
        output_.arm_offset = arm_.pos;
        output_.pitch_offset = pitch_.pos;
        output_.fov_offset = fov_.pos;
        output_.energy = energy_;
        return true;
    }

    double composeSafePitch(double base_pitch) const
    {
        if (!std::isfinite(base_pitch))
        {
            return 0.0;
        }
        return std::clamp(base_pitch + output_.pitch_offset,
                          -kHitShakeMaxAbsolutePitch, kHitShakeMaxAbsolutePitch);
    }

    double composeSafeArm(double base_arm,
                          double min_clearance = kHitShakeSpringArmClearance,
                          double max_clearance = std::numeric_limits<double>::infinity()) const
    {
        if (!std::isfinite(base_arm) || !std::isfinite(min_clearance))
        {
            return kHitShakeSpringArmClearance;
        }
        const double floor_arm = std::max(min_clearance, kHitShakeSpringArmClearance);
        if (std::isnan(max_clearance) || max_clearance < 0.0)
        {
            return floor_arm;
        }
        if (std::isinf(max_clearance))
        {
            return std::max(floor_arm, base_arm + output_.arm_offset);
        }
        const double safe_floor = std::min(floor_arm, max_clearance);
        return std::clamp(base_arm + output_.arm_offset, safe_floor, max_clearance);
    }

  private:
    double channelVelCap(double max_offset) const
    {
        return max_offset * config_.omega * kHitShakePeakVelocityFactor;
    }

    static double softKick(double raw_kick, double vel_cap, double headroom)
    {
        return headroom * vel_cap * std::tanh(raw_kick / vel_cap);
    }

    void stepPitchWithRateLimit(double dt, double prev_pitch)
    {
        pitch_.advanceAnalytical(dt, config_.omega, config_.zeta);
        const double raw_clamped = std::clamp(pitch_.pos, -config_.max_pitch_offset,
                                              config_.max_pitch_offset);
        const double max_delta = config_.max_angular_rate * kHitShakeRateRoundingGuard * dt;
        const double limited_delta = std::clamp(raw_clamped - prev_pitch, -max_delta, max_delta);
        const double next_pitch = std::clamp(prev_pitch + limited_delta,
                                             -config_.max_pitch_offset, config_.max_pitch_offset);
        const bool hit_ceiling = next_pitch >= config_.max_pitch_offset && pitch_.vel > 0.0;
        const bool hit_floor = next_pitch <= -config_.max_pitch_offset && pitch_.vel < 0.0;
        pitch_.pos = next_pitch;
        if (hit_ceiling || hit_floor)
        {
            pitch_.vel = 0.0;
        }
        else
        {
            pitch_.vel = std::clamp(pitch_.vel, -config_.max_angular_rate,
                                    config_.max_angular_rate);
        }
        if (std::abs(pitch_.pos) < kHitShakeSettleEpsilon
            && std::abs(pitch_.vel) < kHitShakeSettleEpsilon && std::abs(pitch_.pos) <= max_delta
            && std::abs(prev_pitch) <= max_delta)
        {
            pitch_.pos = 0.0;
            pitch_.vel = 0.0;
        }
        const double raw_rate = (pitch_.pos - prev_pitch) / dt;
        output_.angular_rate = std::isfinite(raw_rate)
            ? std::clamp(raw_rate, -config_.max_angular_rate, config_.max_angular_rate)
            : 0.0;
    }

    HitShakeConfig config_{};
    double energy_ = 0.0;
    HitShakeChannel arm_{};
    HitShakeChannel pitch_{};
    HitShakeChannel fov_{};
    HitShakeOutput output_{};
};
} // namespace zenith::cinema
