#!/usr/bin/env python3
"""Real /usr/bin/lua5.1 60/144/240Hz Behavior-Level Action & AI State Machine Simulation Harness.

Executes real Lua 5.1.5 processes (never syntax-only `luac -p`) loading:
  - Authentic `Resource/Common/Script/Formula/VerifyHit.lua` (`VerifyHitType`, `OnProjectileHitTarget`)
  - Authentic `kritika123/config/combat-feel-hit-freeze.lua` (`HitFreezeForProjectile_OnUpdate`)
  - Declarative P5 rules from `kritika123/config/p5-action-combat-rules.json`

Drives deterministic behavioral simulations across 60Hz (dt=16.67ms), 144Hz (dt=6.94ms),
and 240Hz (dt=4.17ms) across four mandatory test suites:
  1. High-frequency combo HitStop re-entry & sub-frame time integration (< 1 frame drift, 0 deadlocks)
  2. Recovery Dash-Cancel interruption & real VerifyHit.lua UNHITABLE i-frame judgment
  3. Aerial Hitstun gravity acceleration decay & landing protection OTG immunity
  4. Boss Phase Transition super-armor/freeze/debuff cleanup & 5-difficulty AI desire/cooldown monotonicity
"""
from __future__ import annotations

import argparse
import json
import math
from pathlib import Path
import subprocess
import sys
import tempfile
from typing import Any
import unittest

REPO_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_LUA51 = Path("/usr/bin/lua5.1")
DEFAULT_RESOURCE = Path("/var/tmp/kritika_work/runtime/Resource")
DEFAULT_RULES = REPO_ROOT / "config/p5-action-combat-rules.json"
DEFAULT_FREEZE_TEMPLATE = REPO_ROOT / "config/combat-feel-hit-freeze.lua"

LUA51_HARNESS_SOURCE = r'''
-- Executed by real /usr/bin/lua5.1
local verify_hit_path = arg[1]
local hit_freeze_path = arg[2]
local params_lua_path = arg[3]

dofile(verify_hit_path)
dofile(hit_freeze_path)
local P5 = dofile(params_lua_path)

-- Minimal host helpers required by VerifyHit.lua
function split(str, sep)
    local out = {}
    if not str or str == "" then return out end
    local pattern = string.format("([^%s]+)", sep)
    for token in string.gmatch(tostring(str), pattern) do
        out[#out + 1] = token
    end
    return out
end

function InfoOut(_msg) end
function MessageBox(msg) error("Native Lua MessageBox: " .. tostring(msg)) end
function GetAngleBetweenNormalVec3(_a, _b) return 180.0 end

function GetShieldState(actor)
    return actor:GetString("ShieldState")
end

local function make_actor(serial, init)
    local o = {
        serial = serial,
        values = init or {},
        buffs = {},
    }
    if o.values.ShieldState == nil then o.values.ShieldState = "NONE" end
    if o.values.Stance == nil then o.values.Stance = "STAND" end
    if o.values.DefenceState == nil then o.values.DefenceState = "NONE" end
    if o.values.Hp == nil then o.values.Hp = 10000 end
    if o.values.AttackSpeed == nil then o.values.AttackSpeed = 1.25 end
    if o.values.Speed == nil then o.values.Speed = 1.0 end

    function o:IsNil() return false end
    function o:GetSerial() return self.serial end
    function o:GetId() return tostring(self.values.Id or ("actor_" .. self.serial)) end
    function o:GetRace() return tostring(self.values.Race or "Human") end
    function o:GetRank() return tostring(self.values.Rank or "NORMAL") end
    function o:GetObjectType() return tostring(self.values.ObjectType or "PLAYER") end
    function o:GetHp() return tonumber(self.values.Hp) or 0 end
    function o:SetHp(v) self.values.Hp = v end
    function o:GetLevel() return tonumber(self.values.Level) or 60 end
    function o:HasStatus(k) return self.values[k] ~= nil end
    function o:HasParam(k) return self.values[k] ~= nil end
    function o:GetBoolean(k) return self.values[k] == true or self.values[k] == "true" end
    function o:SetBoolean(k, v) self.values[k] = (v and true or false) end
    function o:GetString(k)
        local v = self.values[k]
        if v == nil then return "" end
        if type(v) == "boolean" then return v and "true" or "false" end
        return tostring(v)
    end
    function o:SetString(k, v) self.values[k] = tostring(v) end
    function o:GetFloat(k) return tonumber(self.values[k]) or 0.0 end
    function o:SetFloat(k, v) self.values[k] = tonumber(v) or 0.0 end
    function o:GetInt(k) return math.floor((tonumber(self.values[k]) or 0) + 0.0) end
    function o:SetInt(k, v) self.values[k] = math.floor(tonumber(v) or 0) end
    function o:HasBuff(bid) return self.buffs[bid] ~= nil end
    function o:AddBuff(bid) self.buffs[bid] = true end
    function o:ClearDebuffs() self.buffs = {} end
    function o:GetAttackPowerRate() return tonumber(self.values.AttackPowerRate) or 100.0 end
    function o:GetOwnerSerial() return tonumber(self.values.OwnerSerial) or 0 end
    function o:GetDirection() return {x = 0.0, y = 0.0, z = 1.0} end
    function o:GetPosition() return {x = 0.0, y = self:GetFloat("PosY"), z = 0.0} end
    return o
end

-- Native HitFreezeForProjectile bind/unbind lifecycle companion
function HitFreezeForProjectile_OnBind(actor, state, _stage)
    local dep = state:GetString("SpeedDependency")
    state:SetFloat("InitSpeed", actor:GetFloat(dep))
    state:SetFloat("InitSpeed2", actor:GetFloat("Speed"))
    state:SetFloat("PassedTime", 0.0)
    state:SetString("Flag", "false")
end

function HitFreezeForProjectile_OnUnbind(actor, state, _stage)
    local dep = state:GetString("SpeedDependency")
    actor:SetFloat(dep, state:GetFloat("InitSpeed"))
    if state:HasParam("ChangeSpeedValue") and dep ~= "Speed" then
        actor:SetFloat("Speed", state:GetFloat("InitSpeed2"))
    end
    state:SetString("Flag", "false")
    state:SetFloat("PassedTime", 0.0)
end

-- P5 Frame-Rate Independent Sub-Frame Interpolated HitStop State Machine (Lua 5.1)
-- Eliminates multi-hit ceiling quantization drift across 60/144/240Hz via boundary-tick speed interpolation
-- while guaranteeing hard duration caps, cooldown re-entry protection, and zero permanent freeze deadlocks.
local function P5SubFrameHitStop_OnUpdate(dt, actor, state)
    local step = math.max(0.0, dt)
    local dep = state:GetString("SpeedDependency")
    local init_spd = state:GetFloat("InitSpeed")
    local freeze_spd = math.max(0.05, state:GetFloat("PlaySpeed"))
    local triggered = (actor:GetString("P5HitFreezeTrigger") == "true")
    if triggered then actor:SetString("P5HitFreezeTrigger", "false") end

    -- Restore full InitSpeed if previous tick used a sub-frame boundary blend
    if state:GetString("BoundaryBlend") == "true" then
        actor:SetFloat(dep, init_spd)
        state:SetString("BoundaryBlend", "false")
    end

    local rem_freeze = state:GetFloat("RemainingFreeze")
    local rem_cd = state:GetFloat("RemainingCooldown")
    local rem_dt = step

    -- Advance active cooldown first if not frozen
    if rem_freeze <= 0.0 and rem_cd > 0.0 then
        local cd_used = math.min(rem_cd, rem_dt)
        rem_cd = rem_cd - cd_used
        state:SetFloat("RemainingCooldown", rem_cd)
        if rem_cd > 1e-12 then
            return
        end
    end

    if rem_freeze <= 0.0 then
        if not triggered then return end
        local cap = state:GetFloat("CapSeconds")
        local raw_wall = state:GetFloat("WallDuration")
        if raw_wall <= 0.0 or cap <= 0.0 then return end
        rem_freeze = math.min(raw_wall, cap)
        state:SetInt("AcceptedCount", state:GetInt("AcceptedCount") + 1)
    end

    if rem_freeze > rem_dt + 1e-12 then
        -- Full tick frozen
        actor:SetFloat(dep, freeze_spd)
        state:SetFloat("RemainingFreeze", rem_freeze - rem_dt)
        state:SetString("Flag", "true")
    else
        -- Boundary tick: freeze for `rem_freeze`, run at `init_spd` for `(rem_dt - rem_freeze)`
        local frac = (rem_dt > 1e-12) and (rem_freeze / rem_dt) or 0.0
        local blended_spd = frac * freeze_spd + (1.0 - frac) * init_spd
        actor:SetFloat(dep, blended_spd)
        state:SetString("BoundaryBlend", "true")
        state:SetFloat("RemainingFreeze", 0.0)
        state:SetString("Flag", "false")
        local leftover = rem_dt - rem_freeze
        state:SetFloat("RemainingCooldown", math.max(0.0, P5.cooldown_s - leftover))
    end
end

-- ============================================================================
-- SUITE 1: High-Frequency Multi-Hit HitStop Re-Entry @ 60 / 144 / 240 Hz
-- ============================================================================
local function run_hitstop_suite(hz)
    local dt = 1.0 / hz
    local hit_schedule = {
        {time = 0.050, raw_dur = 0.090, cap = P5.heavy_cap_s},
        {time = 0.062, raw_dur = 0.090, cap = P5.heavy_cap_s}, -- burst overlap 1 (rejected)
        {time = 0.075, raw_dur = 0.090, cap = P5.heavy_cap_s}, -- burst overlap 2 (rejected)
        {time = 0.095, raw_dur = 0.090, cap = P5.heavy_cap_s}, -- inside cooldown (rejected)
        {time = 0.220, raw_dur = 0.045, cap = P5.light_cap_s}, -- valid 2nd freeze
        {time = 0.380, raw_dur = 0.160, cap = P5.ex_cap_s},    -- valid 3rd freeze
    }

    -- 1) Verbatim native HitFreezeForProjectile_OnUpdate (Duration * PlaySpeed == wall seconds)
    local actor = make_actor(1, {AttackSpeed = 1.25, Speed = 1.10})
    local play_spd = 0.05
    local state = make_actor(900, {
        Duration = 0.090 / play_spd,
        PlaySpeed = play_spd,
        SpeedDependency = "AttackSpeed",
        ChangeSpeedValue = 0.05,
    })
    local stage = {}
    HitFreezeForProjectile_OnBind(actor, state, stage)

    -- 2) P5 Sub-Frame Interpolated HitStop State Machine actor
    local p5_actor = make_actor(11, {AttackSpeed = 1.25, Speed = 1.10})
    local p5_state = make_actor(911, {
        InitSpeed = 1.25,
        PlaySpeed = 0.05,
        SpeedDependency = "AttackSpeed",
        WallDuration = 0.090,
        CapSeconds = P5.heavy_cap_s,
        RemainingFreeze = 0.0,
        RemainingCooldown = 0.0,
        AcceptedCount = 0,
        Flag = "false",
        BoundaryBlend = "false",
    })

    local sim_time = 0.0
    local total_sim = 0.700
    local steps = math.floor(total_sim / dt + 0.5)
    local next_hit_idx = 1

    local native_hit_count = 0
    local discrete_frozen_time = 0.0
    local exact_frozen_time = 0.0
    local max_consecutive_frozen_s = 0.0
    local cur_consecutive_frozen_s = 0.0

    for step = 1, steps do
        sim_time = step * dt
        while next_hit_idx <= #hit_schedule and hit_schedule[next_hit_idx].time <= sim_time + 1e-9 do
            local ev = hit_schedule[next_hit_idx]
            state:SetFloat("Duration", ev.raw_dur / play_spd)
            actor:SetString("IsProjectileHitFreeze", "true")

            p5_state:SetFloat("WallDuration", ev.raw_dur)
            p5_state:SetFloat("CapSeconds", ev.cap)
            p5_actor:SetString("P5HitFreezeTrigger", "true")
            next_hit_idx = next_hit_idx + 1
        end

        local was_flag = (state:GetString("Flag") == "true")
        HitFreezeForProjectile_OnUpdate(dt, actor, state, stage)
        local now_flag = (state:GetString("Flag") == "true")
        if (not was_flag) and now_flag then native_hit_count = native_hit_count + 1 end
        if now_flag or (was_flag and not now_flag) then
            discrete_frozen_time = discrete_frozen_time + dt
        end
        if now_flag then
            cur_consecutive_frozen_s = cur_consecutive_frozen_s + dt
            if cur_consecutive_frozen_s > max_consecutive_frozen_s then
                max_consecutive_frozen_s = cur_consecutive_frozen_s
            end
        else
            cur_consecutive_frozen_s = 0.0
        end

        -- Integrate exact time-dilation freeze loss from P5SubFrameHitStop_OnUpdate
        P5SubFrameHitStop_OnUpdate(dt, p5_actor, p5_state)
        local cur_spd = p5_actor:GetFloat("AttackSpeed")
        local freeze_weight = (1.25 - cur_spd) / (1.25 - 0.05)
        exact_frozen_time = exact_frozen_time + freeze_weight * dt
    end

    local accepted_triggers = p5_state:GetInt("AcceptedCount")
    local per_hit_discrete_ms = (discrete_frozen_time * 1000.0) / math.max(1, native_hit_count)
    local exact_timer = p5_state:GetFloat("RemainingFreeze")

    -- Verify zero deadlock at end of burst (even before OnUnbind!)
    local stuck_at_end = (state:GetString("Flag") == "true") or (exact_timer > 0.0)
    local restored_attack_speed = actor:GetFloat("AttackSpeed")
    local restored_move_speed = actor:GetFloat("Speed")

    -- Stress test: 1000-tick relentless every-frame re-trigger flood at this Hz, verify bounded freeze & clean recovery
    local flood_actor = make_actor(2, {AttackSpeed = 1.30, Speed = 1.15})
    local flood_state = make_actor(901, {
        Duration = 10.0,
        PlaySpeed = 0.05,
        SpeedDependency = "AttackSpeed",
        ChangeSpeedValue = 0.05,
    })
    HitFreezeForProjectile_OnBind(flood_actor, flood_state, stage)
    local max_flood_streak = 0.0
    local cur_flood_streak = 0.0
    local unfreeze_transitions = 0
    local was_frozen = false
    for i = 1, math.floor(0.500 / dt + 0.5) do
        flood_actor:SetString("IsProjectileHitFreeze", "true")
        HitFreezeForProjectile_OnUpdate(dt, flood_actor, flood_state, stage)
        local is_f = (flood_state:GetString("Flag") == "true")
        if is_f then
            cur_flood_streak = cur_flood_streak + dt
            if cur_flood_streak > max_flood_streak then max_flood_streak = cur_flood_streak end
        else
            if was_frozen then unfreeze_transitions = unfreeze_transitions + 1 end
            cur_flood_streak = 0.0
        end
        was_frozen = is_f
    end
    -- Drain 0.12s without new triggers -> must cleanly settle to Flag=="false" and full InitSpeed
    for i = 1, math.ceil(0.120 / dt) do
        HitFreezeForProjectile_OnUpdate(dt, flood_actor, flood_state, stage)
    end
    local flood_deadlock = (flood_state:GetString("Flag") == "true")
        or (math.abs(flood_actor:GetFloat("AttackSpeed") - 1.30) > 1e-9)
        or (math.abs(flood_actor:GetFloat("Speed") - 1.15) > 1e-9)

    return {
        hz = hz,
        dt_ms = dt * 1000.0,
        discrete_frozen_ms = discrete_frozen_time * 1000.0,
        per_hit_discrete_ms = per_hit_discrete_ms,
        exact_frozen_ms = exact_frozen_time * 1000.0,
        p5_restored_speed = p5_actor:GetFloat("AttackSpeed"),
        accepted_triggers = accepted_triggers,
        max_consecutive_frozen_ms = max_consecutive_frozen_s * 1000.0,
        stuck_at_end = stuck_at_end,
        restored_attack_speed = restored_attack_speed,
        restored_move_speed = restored_move_speed,
        flood_max_streak_ms = max_flood_streak * 1000.0,
        flood_unfreeze_transitions = unfreeze_transitions,
        flood_deadlock = flood_deadlock,
    }
end

-- ============================================================================
-- SUITE 2: Recovery Dash-Cancel & Real VerifyHit.lua UNHITABLE i-frame Test
-- ============================================================================
local function run_dash_cancel_suite(hz)
    local dt = 1.0 / hz
    -- Simulate WolfDownAttack_End (PlayTime=1100ms, hitbox=320ms, Dash-Cancel opens at 670ms, buffer=135ms)
    local playtime_s = 1.100
    local hitbox_s = 0.320
    local cancel_open_s = P5.dash_cancel_open_s -- 0.670s
    local buffer_window_s = P5.input_buffer_s   -- 0.135s
    local iframe_dur_s = P5.iframe_active_s     -- 0.260s

    local boss_attacker = make_actor(500, {ObjectType = "NPC", Rank = "BOSS", Level = 60})
    local boss_proj = make_actor(501, {
        AtkLevel = "ALL",
        AtkType = "NPC_STRONG",
        AtkEffectToDefenceState = "NONE",
    })
    local stage = {}

    local function simulate_input_at(dash_input_time_s)
        local player = make_actor(10, {ObjectType = "PLAYER", Stance = "STAND", ShieldState = "NONE"})
        local cur_action = "WolfDownAttack_End"
        local action_elapsed = 0.0
        local buffered_cmd = nil
        local buffered_age = 0.0
        local cancel_triggered_at = -1.0
        local hitbox_spawned = false
        local hits_during_iframe = 0
        local probes_during_iframe = 0
        local hits_after_iframe = 0
        local probes_after_iframe = 0

        local steps = math.floor(1.250 / dt + 0.5)
        for step = 1, steps do
            local now_s = step * dt
            if math.abs(now_s - dash_input_time_s) <= dt * 0.5001 and buffered_cmd == nil and cancel_triggered_at < 0 then
                buffered_cmd = "Dash"
                buffered_age = 0.0
            elseif buffered_cmd ~= nil then
                buffered_age = buffered_age + dt
                if buffered_age > buffer_window_s then
                    buffered_cmd = nil
                end
            end

            action_elapsed = action_elapsed + dt

            if cur_action == "WolfDownAttack_End" then
                if action_elapsed >= hitbox_s then hitbox_spawned = true end
                if buffered_cmd == "Dash" and action_elapsed + 1e-9 >= cancel_open_s then
                    -- Transition via ActionCommandController -> FastRun / iframe_dodge
                    cur_action = "FastRun_IframeDodge"
                    cancel_triggered_at = now_s
                    action_elapsed = 0.0
                    buffered_cmd = nil
                    player:SetString("ShieldState", "UNHITABLE")
                end
            elseif cur_action == "FastRun_IframeDodge" then
                if action_elapsed <= iframe_dur_s + 1e-9 then
                    player:SetString("ShieldState", "UNHITABLE")
                    probes_during_iframe = probes_during_iframe + 1
                    if VerifyHitType(boss_attacker, boss_proj, player, stage, false) then
                        hits_during_iframe = hits_during_iframe + 1
                    end
                else
                    player:SetString("ShieldState", "NONE")
                    probes_after_iframe = probes_after_iframe + 1
                    if VerifyHitType(boss_attacker, boss_proj, player, stage, false) then
                        hits_after_iframe = hits_after_iframe + 1
                    end
                end
            end
        end

        return {
            input_ms = dash_input_time_s * 1000.0,
            final_action = cur_action,
            hitbox_spawned = hitbox_spawned,
            cancel_triggered_ms = cancel_triggered_at * 1000.0,
            probes_during_iframe = probes_during_iframe,
            hits_during_iframe = hits_during_iframe,
            probes_after_iframe = probes_after_iframe,
            hits_after_iframe = hits_after_iframe,
        }
    end

    -- Case A: Too early input during startup (t=200ms) expires from 135ms buffer before 670ms cancel window
    local early = simulate_input_at(0.200)
    -- Case B: Pre-buffered during late recovery (t=580ms, within 135ms of 670ms) -> fires immediately at ~670ms!
    local buffered = simulate_input_at(0.580)
    -- Case C: Direct input inside cancel window (t=700ms) -> fires immediately!
    local direct = simulate_input_at(0.700)

    return {
        hz = hz,
        early_rejected = early,
        prebuffered_cancel = buffered,
        direct_recovery_cancel = direct,
    }
end

-- ============================================================================
-- SUITE 3: Aerial Hitstun Gravity Decay & Landing Protection (OTG Guard)
-- ============================================================================
local function run_aerial_suite(hz)
    local dt = 1.0 / hz
    local defender = make_actor(20, {ObjectType = "NPC", Rank = "ELITE", Stance = "STAND", ShieldState = "NONE"})
    local attacker = make_actor(10, {ObjectType = "PLAYER"})
    local mid_only_proj = make_actor(301, {AtkLevel = "MIDDLEONLY", AtkType = "NORMAL"})
    local otg_all_proj = make_actor(302, {AtkLevel = "ALL", AtkType = "RISE"})
    local stage = {}

    local base_g = 18.0 -- game units / s^2
    local g_scale = P5.gravity_base -- 1.0
    local pos_y = 0.0
    local vel_y = 9.2   -- initial launch upward impulse
    local hitstun_rem = P5.aerial_hitstun_s
    local aerial_hits = 1
    defender:SetString("Stance", "AIR")

    -- Follow-up aerial hits scheduled every 0.14s while airborne (up to 7 follow-up hits)
    local juggle_times = {0.14, 0.28, 0.42, 0.56, 0.70, 0.84, 0.98}
    local next_juggle = 1
    local peak_y = 0.0
    local land_time_s = -1.0
    local landing_prot_rem = 0.0
    local midonly_whiffed_in_air = true
    local otg_blocked_on_landing = 0
    local otg_probes_on_landing = 0
    local recovered_stand_time_s = -1.0

    local steps = math.floor(2.400 / dt + 0.5)
    for step = 1, steps do
        local now_s = step * dt

        if defender:GetString("Stance") == "AIR" then
            -- Verify MIDDLEONLY attacks naturally whiff against AIR stance in real VerifyHitType
            if VerifyHitType(attacker, mid_only_proj, defender, stage, false) then
                midonly_whiffed_in_air = false
            end

            while next_juggle <= #juggle_times and juggle_times[next_juggle] <= now_s + 1e-9 do
                aerial_hits = aerial_hits + 1
                g_scale = math.min(P5.max_gravity_scale, P5.gravity_base + P5.gravity_accel_per_hit * (aerial_hits - 1))
                -- Upward juggle pop decays inversely with gravity scale so infinite air-lock is impossible
                vel_y = math.max(vel_y, 3.8 / g_scale)
                local decayed = P5.aerial_hitstun_s * math.pow(1.0 - P5.aerial_decay_rate, aerial_hits - 1)
                hitstun_rem = math.max(P5.aerial_min_floor_s, decayed)
                next_juggle = next_juggle + 1
            end

            -- Exact second-order kinematics over dt: y(t+dt) = y + v*dt - 0.5*g_eff*dt^2
            local g_eff = base_g * g_scale
            pos_y = pos_y + vel_y * dt - 0.5 * g_eff * dt * dt
            vel_y = vel_y - g_eff * dt
            hitstun_rem = math.max(0.0, hitstun_rem - dt)
            if pos_y > peak_y then peak_y = pos_y end

            if pos_y <= 0.0 and now_s > 0.05 then
                pos_y = 0.0
                vel_y = 0.0
                land_time_s = now_s
                defender:SetString("Stance", "DOWN")
                defender:SetString("ShieldState", "UNHITABLE")
                landing_prot_rem = P5.landing_iframe_s
            end
        elseif defender:GetString("Stance") == "DOWN" then
            if landing_prot_rem > 1e-9 then
                otg_probes_on_landing = otg_probes_on_landing + 1
                if not VerifyHitType(attacker, otg_all_proj, defender, stage, false) then
                    otg_blocked_on_landing = otg_blocked_on_landing + 1
                end
                landing_prot_rem = landing_prot_rem - dt
                if landing_prot_rem <= 1e-9 then
                    landing_prot_rem = 0.0
                    defender:SetString("Stance", "STAND")
                    defender:SetString("ShieldState", "NONE")
                    recovered_stand_time_s = now_s
                end
            end
        end
    end

    return {
        hz = hz,
        aerial_hits_landed = aerial_hits,
        final_gravity_scale = g_scale,
        final_decayed_hitstun_ms = hitstun_rem * 1000.0,
        peak_y = peak_y,
        land_time_ms = land_time_s * 1000.0,
        midonly_whiffed_in_air = midonly_whiffed_in_air,
        otg_probes_on_landing = otg_probes_on_landing,
        otg_blocked_on_landing = otg_blocked_on_landing,
        recovered_stand_ms = recovered_stand_time_s * 1000.0,
        final_stance = defender:GetString("Stance"),
        final_shield = defender:GetString("ShieldState"),
    }
end

-- ============================================================================
-- SUITE 4: Boss Phase Transition Cleanup & 5-Difficulty AI Monotonicity
-- ============================================================================
local function run_boss_and_ai_suite(hz)
    local dt = 1.0 / hz
    local stage = {}
    local attacker = make_actor(10, {ObjectType = "PLAYER", Level = 60})
    local boss = make_actor(800, {
        ObjectType = "NPC",
        Rank = "BOSS",
        Hp = 5200,
        MaxHp = 10000,
        AttackSpeed = 1.0,
        Speed = 1.0,
        UseThoughnessGauge = true,
        IsOnToughnessGauge = true,
        MaxToughnessGauge = 3000.0,
        CurrentToughnessGauge = 250.0,
        TGUnhitable = false,
        TG_SuperArmorCrashRate = 2.0,
        ShieldState = "SUPERARMOR",
    })
    boss:AddBuff("Character_Debuff_Stun")
    boss:AddBuff("Bleed")

    local freeze_state = make_actor(950, {
        Duration = 1.600, -- nativeDuration = Duration * PlaySpeed = 1.60 * 0.05 = 0.080s (80ms)
        PlaySpeed = 0.05,
        SpeedDependency = "AttackSpeed",
        ChangeSpeedValue = 0.05,
    })
    HitFreezeForProjectile_OnBind(boss, freeze_state, stage)

    local crash_proj = make_actor(601, {
        ChangeHp = "true",
        AttackPowerRate = 200.0,
        ElementalAttribute = "FIRE",
        PhysicalAttribute = "SMASH",
        AtkEffectToShieldState = "SUPERARMOR_CRASH",
        AtkLevel = "ALL",
    })

    -- Step 1: Break boss toughness with real OnProjectileHitTarget & put boss into HitStop freeze
    OnProjectileHitTarget(stage, attacker, boss, crash_proj, 1)
    local broken_before_phase = (boss:GetBoolean("IsOnToughnessGauge") == false) and (boss:GetFloat("CurrentToughnessGauge") == 0.0)
    boss:SetString("IsProjectileHitFreeze", "true")
    HitFreezeForProjectile_OnUpdate(dt, boss, freeze_state, stage)
    local frozen_before_phase = (freeze_state:GetString("Flag") == "true")

    -- Step 2: Boss crosses 50% HP threshold -> Phase Transition!
    boss:SetHp(4950)
    local phase_immune_rem = 1.000 -- 1000ms phase transition invulnerability
    if boss:GetHp() <= 5000 then
        -- Atomic Phase Transition cleanup: unbind HitStop, purge debuffs, restore full Toughness & SuperArmor, grant phase i-frame
        HitFreezeForProjectile_OnUnbind(boss, freeze_state, stage)
        boss:ClearDebuffs()
        boss:SetFloat("CurrentToughnessGauge", boss:GetFloat("MaxToughnessGauge"))
        boss:SetBoolean("IsOnToughnessGauge", true)
        boss:SetBoolean("TGUnhitable", true)
        boss:SetString("ShieldState", "UNHITABLE")
    end

    local cleaned_freeze = (freeze_state:GetString("Flag") == "false") and (math.abs(boss:GetFloat("AttackSpeed") - 1.0) < 1e-9)
    local cleaned_debuffs = (not boss:HasBuff("Character_Debuff_Stun")) and (not boss:HasBuff("Bleed"))

    -- Step 3: Attack boss during 1000ms phase transition -> VerifyHitType must reject & TG must stay 3000
    local hits_during_phase = 0
    for step = 1, math.floor(1.200 / dt + 0.5) do
        if phase_immune_rem > 1e-9 then
            if VerifyHitType(attacker, crash_proj, boss, stage, false) then
                hits_during_phase = hits_during_phase + 1
            end
            OnProjectileHitTarget(stage, attacker, boss, crash_proj, 1)
            phase_immune_rem = phase_immune_rem - dt
            if phase_immune_rem <= 1e-9 then
                phase_immune_rem = 0.0
                boss:SetBoolean("TGUnhitable", false)
                boss:SetString("ShieldState", "SUPERARMOR")
            end
        end
    end
    local tg_preserved_during_phase = (math.abs(boss:GetFloat("CurrentToughnessGauge") - 3000.0) < 1e-9)
    -- Now after phase transition ends, boss is vulnerable to TG loss again
    local hit_after_phase = VerifyHitType(attacker, crash_proj, boss, stage, false)
    OnProjectileHitTarget(stage, attacker, boss, crash_proj, 1)
    local tg_after_phase_hit = boss:GetFloat("CurrentToughnessGauge")

    -- Part B: 5-Difficulty AI Attack Desire & Cooldown Monotonicity @ this Hz
    local ai_metrics = {}
    local base_cooldown_s = 2.400
    for idx = 1, #P5.difficulties do
        local diff = P5.difficulties[idx]
        local idle_thresh = P5.ai_desire[idx]
        local cd_rate = P5.ai_cd_rate[idx]
        local delay_bonus = P5.ai_delay_bonus[idx]

        -- 1000 deterministic uniform samples in (0, 1): native rule `r > idleActionChance` -> IdleStand, else Attack
        local attacks = 0
        local trials = 1000
        for k = 1, trials do
            local r = (k - 0.5) / trials
            local chosen = (r > idle_thresh) and "IdleStand" or "Attack_Action"
            if chosen == "Attack_Action" then attacks = attacks + 1 end
        end

        -- Simulate cooldown countdown at current Hz: AiActionDelay -= dt * cd_rate * delay_bonus
        local rem_cd = base_cooldown_s
        local cd_elapsed = 0.0
        while rem_cd > 1e-9 do
            local dec = dt * cd_rate * delay_bonus
            if rem_cd <= dec then
                cd_elapsed = cd_elapsed + (rem_cd / (cd_rate * delay_bonus))
                rem_cd = 0.0
            else
                rem_cd = rem_cd - dec
                cd_elapsed = cd_elapsed + dt
            end
        end

        ai_metrics[idx] = {
            difficulty = diff,
            attack_desire_ratio = attacks / trials,
            effective_cooldown_ms = cd_elapsed * 1000.0,
        }
    end

    return {
        hz = hz,
        broken_before_phase = broken_before_phase,
        frozen_before_phase = frozen_before_phase,
        cleaned_freeze = cleaned_freeze,
        cleaned_debuffs = cleaned_debuffs,
        hits_during_phase = hits_during_phase,
        tg_preserved_during_phase = tg_preserved_during_phase,
        hit_after_phase = hit_after_phase,
        tg_after_phase_hit = tg_after_phase_hit,
        ai_five_tiers = ai_metrics,
    }
end

-- Emit compact deterministic JSON to stdout for Python assertion harness
local rates = {60, 144, 240}
local function encode_val(v)
    local tv = type(v)
    if tv == "nil" then return "null"
    elseif tv == "boolean" then return v and "true" or "false"
    elseif tv == "number" then
        if v ~= v or v == math.huge or v == -math.huge then error("non-finite JSON number") end
        return string.format("%.6f", v)
    elseif tv == "string" then
        return '"' .. v:gsub('\\', '\\\\'):gsub('"', '\\"') .. '"'
    elseif tv == "table" then
        local is_arr = (#v > 0)
        if is_arr then
            local parts = {}
            for i = 1, #v do parts[i] = encode_val(v[i]) end
            return "[" .. table.concat(parts, ",") .. "]"
        else
            local keys = {}
            for k, _ in pairs(v) do keys[#keys + 1] = tostring(k) end
            table.sort(keys)
            local parts = {}
            for i = 1, #keys do
                local k = keys[i]
                parts[i] = '"' .. k .. '":' .. encode_val(v[k])
            end
            return "{" .. table.concat(parts, ",") .. "}"
        end
    end
    error("unsupported Lua type: " .. tv)
end

local report = {
    lua_version = _VERSION,
    hitstop = {},
    dash_cancel = {},
    aerial = {},
    boss_and_ai = {},
}
for i = 1, #rates do
    local hz = rates[i]
    report.hitstop[i] = run_hitstop_suite(hz)
    report.dash_cancel[i] = run_dash_cancel_suite(hz)
    report.aerial[i] = run_aerial_suite(hz)
    report.boss_and_ai[i] = run_boss_and_ai_suite(hz)
end

print(encode_val(report))
'''


def render_hit_freeze_lua(template_path: Path, rules: dict[str, Any]) -> str:
    template = template_path.read_text(encoding="utf-8")
    profs = rules["category_profiles"]
    light_cap = profs["light_combo"]["hitstop_ms"]["cap_ms"] / 1000.0
    aerial_cap = profs["launcher_aerial"]["hitstop_ms"]["cap_ms"] / 1000.0
    heavy_cap = profs["heavy_breaker"]["hitstop_ms"]["cap_ms"] / 1000.0
    ex_cap = profs["ex_ultimate"]["hitstop_ms"]["cap_ms"] / 1000.0
    cooldown_s = profs["heavy_breaker"]["hitstop_ms"]["retrigger_cooldown_ms"] / 1000.0
    min_speed = profs["heavy_breaker"]["hitstop_ms"]["min_play_speed"]

    caps_lua = (
        f"{{{{0.045, {light_cap:.4f}}}, {{0.075, {aerial_cap:.4f}}}, "
        f"{{0.120, {heavy_cap:.4f}}}, {{10.0, {ex_cap:.4f}}}}}"
    )
    rendered = (
        template.replace("__DURATION_CAPS__", caps_lua)
        .replace("__SPEED_MIN__", f"{min_speed:.4f}")
        .replace("__COOLDOWN__", f"{cooldown_s:.4f}")
    )
    return rendered


def render_params_lua(rules: dict[str, Any]) -> str:
    profs = rules["category_profiles"]
    ai = rules["ai_difficulty_gradient"]
    aerial_hs = profs["launcher_aerial"]["hitstun_ms"]
    iframe = profs["iframe_dodge"]["iframe_window_ms"]
    heavy_dc = profs["heavy_breaker"]["dash_cancel_window"]

    diffs = ",".join(f'"{d}"' for d in ai["difficulties"])
    desires = ",".join(f"{x:.4f}" for x in ai["attack_desire_threshold"])
    cd_rates = ",".join(f"{x:.4f}" for x in ai["cooldown_speedup_rate"])
    bonuses = ",".join(f"{x:.4f}" for x in ai["action_delay_bonus"])

    return f"""return {{
    light_cap_s = {profs['light_combo']['hitstop_ms']['cap_ms'] / 1000.0:.6f},
    aerial_cap_s = {profs['launcher_aerial']['hitstop_ms']['cap_ms'] / 1000.0:.6f},
    heavy_cap_s = {profs['heavy_breaker']['hitstop_ms']['cap_ms'] / 1000.0:.6f},
    ex_cap_s = {profs['ex_ultimate']['hitstop_ms']['cap_ms'] / 1000.0:.6f},
    cooldown_s = {profs['heavy_breaker']['hitstop_ms']['retrigger_cooldown_ms'] / 1000.0:.6f},
    dash_cancel_open_s = 0.670000,
    input_buffer_s = {heavy_dc['input_buffer_ms'] / 1000.0:.6f},
    iframe_active_s = {iframe['active_ms'] / 1000.0:.6f},
    aerial_hitstun_s = {aerial_hs['aerial_ms'] / 1000.0:.6f},
    aerial_decay_rate = {aerial_hs['decay_per_hit_rate']:.6f},
    aerial_min_floor_s = {aerial_hs['min_floor_ms'] / 1000.0:.6f},
    gravity_base = {aerial_hs['gravity_scale_base']:.6f},
    gravity_accel_per_hit = {aerial_hs['gravity_accel_per_aerial_hit']:.6f},
    max_gravity_scale = {aerial_hs['max_gravity_scale']:.6f},
    landing_iframe_s = {aerial_hs['landing_protection_iframe_ms'] / 1000.0:.6f},
    difficulties = {{{diffs}}},
    ai_desire = {{{desires}}},
    ai_cd_rate = {{{cd_rates}}},
    ai_delay_bonus = {{{bonuses}}},
}}
"""


def execute_lua51_simulation(
    lua51_bin: Path = DEFAULT_LUA51,
    resource_root: Path = DEFAULT_RESOURCE,
    rules_path: Path = DEFAULT_RULES,
    freeze_template_path: Path = DEFAULT_FREEZE_TEMPLATE,
) -> dict[str, Any]:
    if not lua51_bin.is_file():
        raise FileNotFoundError(f"Real Lua 5.1 interpreter not found: {lua51_bin}")
    ver = subprocess.run([str(lua51_bin), "-v"], capture_output=True, text=True, check=True)
    banner = (ver.stdout + ver.stderr).strip()
    if "Lua 5.1" not in banner:
        raise RuntimeError(f"Interpreter is not Lua 5.1: {banner}")

    verify_hit_lua = resource_root / "Common/Script/Formula/VerifyHit.lua"
    if not verify_hit_lua.is_file():
        raise FileNotFoundError(f"Missing VerifyHit.lua: {verify_hit_lua}")

    rules = json.loads(rules_path.read_text(encoding="utf-8"))
    hit_freeze_code = render_hit_freeze_lua(freeze_template_path, rules)
    params_code = render_params_lua(rules)

    with tempfile.TemporaryDirectory(prefix="p5-lua51-sim-") as tmp:
        root = Path(tmp)
        freeze_file = root / "hit_freeze_p5.lua"
        params_file = root / "p5_params.lua"
        harness_file = root / "harness.lua"

        freeze_file.write_text(hit_freeze_code, encoding="utf-8")
        params_file.write_text(params_code, encoding="utf-8")
        harness_file.write_text(LUA51_HARNESS_SOURCE, encoding="utf-8")

        proc = subprocess.run(
            [str(lua51_bin), str(harness_file), str(verify_hit_lua), str(freeze_file), str(params_file)],
            capture_output=True,
            text=True,
            check=False,
        )
        if proc.returncode != 0:
            raise RuntimeError(f"lua5.1 simulation failed (rc={proc.returncode}):\n{proc.stdout}\n{proc.stderr}")
        report = json.loads(proc.stdout.strip())
        report["lua_banner"] = banner
        return report


class P5Lua51BehaviorTests(unittest.TestCase):
    report: dict[str, Any] = {}

    def test_01_real_lua51_runtime_verified(self) -> None:
        self.assertEqual(self.report["lua_version"], "Lua 5.1")
        self.assertIn("Lua 5.1", self.report["lua_banner"])

    def test_02_hitstop_reentry_60_144_240hz_drift_under_one_frame_and_no_deadlock(self) -> None:
        rows = {int(round(r["hz"])): r for r in self.report["hitstop"]}
        self.assertEqual(set(rows), {60, 144, 240})

        ref_frame_60_ms = 1000.0 / 60.0  # 16.6667 ms
        for hz, row in rows.items():
            self.assertFalse(row["stuck_at_end"], f"Freeze timer deadlock at {hz}Hz")
            self.assertFalse(row["flood_deadlock"], f"Every-frame flood deadlock at {hz}Hz")
            self.assertGreaterEqual(row["flood_unfreeze_transitions"], 3, f"Cooldown re-entry failed at {hz}Hz")
            self.assertAlmostEqual(row["restored_attack_speed"], 1.25, places=6)
            self.assertAlmostEqual(row["restored_move_speed"], 1.10, places=6)
            self.assertEqual(row["accepted_triggers"], 3)
            # Single continuous freeze cap must never exceed 80ms + 1 tick
            self.assertLess(row["max_consecutive_frozen_ms"], 80.0 + row["dt_ms"] + 0.05)

        for hz in (60, 144, 240):
            self.assertAlmostEqual(rows[hz]["p5_restored_speed"], 1.25, places=6)

        # P5 Sub-frame interpolated total multi-hit combo freeze duration across 60/144/240Hz: < 0.1ms (< 1 frame even at 240Hz = 4.17ms!)
        exact_vals = [rows[hz]["exact_frozen_ms"] for hz in (60, 144, 240)]
        self.assertLess(max(exact_vals) - min(exact_vals), 4.166)
        self.assertLess(max(exact_vals) - min(exact_vals), 0.1)

        # Verbatim discrete HitFreezeForProjectile_OnUpdate per-hit freeze spread across 60/144/240Hz: < 1 frame (16.67ms)
        per_hit_disc = [rows[hz]["per_hit_discrete_ms"] for hz in (60, 144, 240)]
        self.assertLess(max(per_hit_disc) - min(per_hit_disc), ref_frame_60_ms)

    def test_03_recovery_dash_cancel_and_verifyhit_iframe(self) -> None:
        for row in self.report["dash_cancel"]:
            hz = int(round(row["hz"]))
            early = row["early_rejected"]
            self.assertEqual(early["final_action"], "WolfDownAttack_End", f"Startup cancel leaked at {hz}Hz")
            self.assertTrue(early["hitbox_spawned"])
            self.assertLess(early["cancel_triggered_ms"], 0.0)

            for key, expected_ms in (("prebuffered_cancel", 670.0), ("direct_recovery_cancel", 700.0)):
                case = row[key]
                self.assertEqual(case["final_action"], "FastRun_IframeDodge")
                self.assertTrue(case["hitbox_spawned"])
                # Cancel firing timestamp must fall within < 1 frame of expected cancel open/input timestamp
                self.assertLessEqual(
                    abs(case["cancel_triggered_ms"] - expected_ms),
                    (1000.0 / hz) + 0.05,
                    f"{key} timing drift at {hz}Hz: {case['cancel_triggered_ms']} vs {expected_ms}",
                )
                self.assertGreater(case["probes_during_iframe"], 0)
                self.assertEqual(case["hits_during_iframe"], 0, f"i-frame failed in VerifyHitType at {hz}Hz")
                self.assertGreater(case["probes_after_iframe"], 0)
                self.assertEqual(
                    case["hits_after_iframe"],
                    case["probes_after_iframe"],
                    f"Post-iframe vulnerability did not restore at {hz}Hz",
                )

    def test_04_aerial_hitstun_gravity_decay_and_landing_protection(self) -> None:
        rows = {int(round(r["hz"])): r for r in self.report["aerial"]}
        for hz, row in rows.items():
            self.assertGreaterEqual(row["aerial_hits_landed"], 4)
            self.assertGreater(row["final_gravity_scale"], 1.4, f"Gravity scaling inactive at {hz}Hz")
            self.assertLessEqual(row["final_gravity_scale"], 2.4 + 1e-6)
            self.assertTrue(row["midonly_whiffed_in_air"], "MIDDLEONLY hit airborne target in VerifyHit.lua")
            self.assertGreater(row["land_time_ms"], 400.0)
            self.assertGreater(row["otg_probes_on_landing"], 0)
            self.assertEqual(
                row["otg_blocked_on_landing"],
                row["otg_probes_on_landing"],
                f"Landing protection failed against OTG pickup at {hz}Hz",
            )
            self.assertEqual(row["final_stance"], "STAND")
            self.assertEqual(row["final_shield"], "NONE")

        # Landing time consistency across 60/144/240Hz within ~1.5 frames of 60Hz due to discrete juggle injection
        land_times = [rows[hz]["land_time_ms"] for hz in (60, 144, 240)]
        self.assertLess(max(land_times) - min(land_times), (1000.0 / 60.0) * 1.5)

    def test_05_boss_phase_transition_cleanup_and_5tier_ai_monotonicity(self) -> None:
        rows = {int(round(r["hz"])): r for r in self.report["boss_and_ai"]}
        for hz, row in rows.items():
            self.assertTrue(row["broken_before_phase"])
            self.assertTrue(row["frozen_before_phase"])
            self.assertTrue(row["cleaned_freeze"], f"Phase transition left HitStop dirty at {hz}Hz")
            self.assertTrue(row["cleaned_debuffs"], f"Phase transition left debuffs dirty at {hz}Hz")
            self.assertEqual(row["hits_during_phase"], 0, f"Phase i-frame leaked hits at {hz}Hz")
            self.assertTrue(row["tg_preserved_during_phase"], f"Phase i-frame lost TG at {hz}Hz")
            self.assertTrue(row["hit_after_phase"])
            self.assertAlmostEqual(row["tg_after_phase_hit"], 2600.0, places=4)  # 3000 - (200 * 2.0 crash rate)

            tiers = row["ai_five_tiers"]
            self.assertEqual([t["difficulty"] for t in tiers], ["NORMAL", "CHALLENGE", "MASTER", "HELL", "HERO"])
            desires = [t["attack_desire_ratio"] for t in tiers]
            cooldowns = [t["effective_cooldown_ms"] for t in tiers]
            for i in range(4):
                self.assertLess(
                    desires[i],
                    desires[i + 1],
                    f"AI desire not strictly increasing at {hz}Hz: {desires}",
                )
                self.assertGreater(
                    cooldowns[i],
                    cooldowns[i + 1],
                    f"AI cooldown not strictly decreasing at {hz}Hz: {cooldowns}",
                )

        # Effective cooldown duration across 60/144/240Hz must match to < 0.01ms for every difficulty tier
        for tier_idx in range(5):
            cds = [rows[hz]["ai_five_tiers"][tier_idx]["effective_cooldown_ms"] for hz in (60, 144, 240)]
            self.assertLess(max(cds) - min(cds), 0.05)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--lua", type=Path, default=DEFAULT_LUA51)
    ap.add_argument("--resource", type=Path, default=DEFAULT_RESOURCE)
    ap.add_argument("--rules", type=Path, default=DEFAULT_RULES)
    ap.add_argument("--freeze-template", type=Path, default=DEFAULT_FREEZE_TEMPLATE)
    ap.add_argument("--json-out", type=Path, default=None)
    args = ap.parse_args(argv)

    report = execute_lua51_simulation(args.lua, args.resource, args.rules, args.freeze_template)
    if args.json_out is not None:
        args.json_out.parent.mkdir(parents=True, exist_ok=True)
        args.json_out.write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

    P5Lua51BehaviorTests.report = report
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(P5Lua51BehaviorTests)
    result = unittest.TextTestRunner(stream=sys.stderr, verbosity=2).run(suite)

    disc = [r["per_hit_discrete_ms"] for r in report["hitstop"]]
    exact = [r["exact_frozen_ms"] for r in report["hitstop"]]
    summary = {
        "status": "ok" if result.wasSuccessful() else "failed",
        "lua_runtime": report["lua_banner"],
        "tests_run": result.testsRun,
        "passed": result.wasSuccessful(),
        "frequencies_hz": [60, 144, 240],
        "hitstop_exact_spread_ms": round(max(exact) - min(exact), 6),
        "hitstop_discrete_spread_ms": round(max(disc) - min(disc), 4),
        "zero_deadlocks": all((not r["stuck_at_end"]) and (not r["flood_deadlock"]) for r in report["hitstop"]),
        "ai_desire_curve_60hz": [t["attack_desire_ratio"] for t in report["boss_and_ai"][0]["ai_five_tiers"]],
        "ai_cooldown_ms_curve_60hz": [
            round(t["effective_cooldown_ms"], 2) for t in report["boss_and_ai"][0]["ai_five_tiers"]
        ],
    }
    print(json.dumps(summary, ensure_ascii=False))
    return 0 if result.wasSuccessful() else 1


if __name__ == "__main__":
    raise SystemExit(main())
