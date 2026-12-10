-- Included only after the original state binding and cleanup code has been verified.
-- This is a local presentation guard; it does not change collision or skill damage.
-- Strict Lua 5.1 syntax, pure ASCII.
if HitFreezeForProjectile_OnBind == nil then
    function HitFreezeForProjectile_OnBind(actor, state, stage)
        local dep = state:GetString("SpeedDependency")
        state:SetFloat("InitSpeed", actor:GetFloat(dep))
        state:SetFloat("InitSpeed2", actor:GetFloat("Speed"))
        state:SetFloat("PassedTime", 0.0)
        state:SetString("Flag", "false")
    end
end

if HitFreezeForProjectile_OnUnbind == nil then
    function HitFreezeForProjectile_OnUnbind(actor, state, stage)
        local dep = state:GetString("SpeedDependency")
        actor:SetFloat(dep, state:GetFloat("InitSpeed"))
        if state:HasParam("ChangeSpeedValue") and dep ~= "Speed" then
            actor:SetFloat("Speed", state:GetFloat("InitSpeed2"))
        end
        state:SetString("Flag", "false")
        state:SetFloat("PassedTime", 0.0)
    end
end

function HitFreezeForProjectile_OnUpdate(dt, actor, state, stage)
    local triggered = actor:GetString("IsProjectileHitFreeze") == "true"
    if triggered then actor:SetString("IsProjectileHitFreeze", "false") end

    local elapsed = state:GetFloat("PassedTime")
    local dep = state:GetString("SpeedDependency")
    local step = math.max(0, dt)
    local changedSpeed = state:HasParam("ChangeSpeedValue")
    local tries = __DURATION_CAPS__

    if state:GetString("Flag") ~= "true" then
        if elapsed < 0 then
            state:SetFloat("PassedTime", math.min(0, elapsed + step))
            return
        end
        if not triggered then return end
        local rawSpeed = state:GetFloat("PlaySpeed")
        local duration = state:GetFloat("Duration")
        if rawSpeed <= 0 or duration <= 0 or rawSpeed ~= rawSpeed or duration ~= duration then return end
        actor:SetFloat(dep, math.max(__SPEED_MIN__, rawSpeed))
        if changedSpeed and dep ~= "Speed" then actor:SetFloat("Speed", state:GetFloat("ChangeSpeedValue")) end
        state:SetString("Flag", "true")
        elapsed = 0
    end

    local nativeDuration = state:GetFloat("Duration") * math.max(0, actor:GetFloat(dep))
    local limit = tries[#tries][2]
    for i = 1, #tries do
        if nativeDuration <= tries[i][1] then
            limit = tries[i][2]
            break
        end
    end
    elapsed = elapsed + step
    local target = math.min(nativeDuration, limit)
    if nativeDuration ~= nativeDuration or elapsed >= target then
        local overshoot = 0
        if nativeDuration == nativeDuration and elapsed > target then
            overshoot = elapsed - target
        end
        actor:SetFloat(dep, state:GetFloat("InitSpeed"))
        if changedSpeed and dep ~= "Speed" then actor:SetFloat("Speed", state:GetFloat("InitSpeed2")) end
        state:SetString("Flag", "false")
        state:SetFloat("PassedTime", math.min(0, -__COOLDOWN__ + overshoot))
        return
    end
    state:SetFloat("PassedTime", elapsed)
end

-- P5 Frame-Rate Independent Sub-Frame Interpolated HitStop State Machine (Lua 5.1).
-- Eliminates multi-hit ceiling quantization drift across 60/144/240Hz via boundary-tick
-- speed interpolation while preserving hard duration caps, cooldown re-entry protection,
-- and zero permanent freeze deadlocks.
function P5SubFrameHitStop_OnBind(actor, state, stage)
    local dep = state:GetString("SpeedDependency")
    state:SetFloat("InitSpeed", actor:GetFloat(dep))
    state:SetFloat("InitSpeed2", actor:GetFloat("Speed"))
    state:SetFloat("RemainingFreeze", 0.0)
    state:SetFloat("RemainingCooldown", 0.0)
    state:SetString("Flag", "false")
    state:SetString("BoundaryBlend", "false")
end

function P5SubFrameHitStop_OnUnbind(actor, state, stage)
    local dep = state:GetString("SpeedDependency")
    actor:SetFloat(dep, state:GetFloat("InitSpeed"))
    if state:HasParam("ChangeSpeedValue") and dep ~= "Speed" then
        actor:SetFloat("Speed", state:GetFloat("InitSpeed2"))
    end
    state:SetFloat("RemainingFreeze", 0.0)
    state:SetFloat("RemainingCooldown", 0.0)
    state:SetString("Flag", "false")
    state:SetString("BoundaryBlend", "false")
end

function P5SubFrameHitStop_OnUpdate(dt, actor, state, stage)
    local step = math.max(0.0, dt)
    local dep = state:GetString("SpeedDependency")
    local init_spd = state:GetFloat("InitSpeed")
    local freeze_spd = math.max(__SPEED_MIN__, state:GetFloat("PlaySpeed"))
    local changedSpeed = state:HasParam("ChangeSpeedValue")
    local triggered = (actor:GetString("P5HitFreezeTrigger") == "true")
    if triggered then actor:SetString("P5HitFreezeTrigger", "false") end

    -- Restore full InitSpeed if previous tick used a sub-frame boundary blend.
    if state:GetString("BoundaryBlend") == "true" then
        actor:SetFloat(dep, init_spd)
        if changedSpeed and dep ~= "Speed" then
            actor:SetFloat("Speed", state:GetFloat("InitSpeed2"))
        end
        state:SetString("BoundaryBlend", "false")
    end

    local rem_freeze = state:GetFloat("RemainingFreeze")
    local rem_cd = state:GetFloat("RemainingCooldown")
    local rem_dt = step

    -- Advance active cooldown first if not frozen.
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
        local raw_wall = state:GetFloat("WallDuration")
        local cap = state:GetFloat("CapSeconds")
        if raw_wall <= 0.0 then
            raw_wall = state:GetFloat("Duration") * math.max(0.0, freeze_spd)
        end
        if cap <= 0.0 then
            local tries = __DURATION_CAPS__
            cap = tries[#tries][2]
            for i = 1, #tries do
                if raw_wall <= tries[i][1] then
                    cap = tries[i][2]
                    break
                end
            end
        end
        if raw_wall <= 0.0 or cap <= 0.0 or raw_wall ~= raw_wall or cap ~= cap then
            return
        end
        rem_freeze = math.min(raw_wall, cap)
        if state.GetInt ~= nil and state.SetInt ~= nil then
            state:SetInt("AcceptedCount", state:GetInt("AcceptedCount") + 1)
        end
    end

    local cooldown_s = __COOLDOWN__
    if state:HasParam("CooldownSeconds") and state:GetFloat("CooldownSeconds") > 0.0 then
        cooldown_s = state:GetFloat("CooldownSeconds")
    end

    if rem_freeze > rem_dt + 1e-12 then
        -- Full tick frozen.
        actor:SetFloat(dep, freeze_spd)
        if changedSpeed and dep ~= "Speed" then
            actor:SetFloat("Speed", state:GetFloat("ChangeSpeedValue"))
        end
        state:SetFloat("RemainingFreeze", rem_freeze - rem_dt)
        state:SetString("Flag", "true")
    else
        -- Boundary tick: freeze for rem_freeze, run at init_spd for (rem_dt - rem_freeze).
        local frac = (rem_dt > 1e-12) and (rem_freeze / rem_dt) or 0.0
        local blended_spd = frac * freeze_spd + (1.0 - frac) * init_spd
        actor:SetFloat(dep, blended_spd)
        if changedSpeed and dep ~= "Speed" then
            local init2 = state:GetFloat("InitSpeed2")
            local chg2 = state:GetFloat("ChangeSpeedValue")
            actor:SetFloat("Speed", frac * chg2 + (1.0 - frac) * init2)
        end
        state:SetString("BoundaryBlend", "true")
        state:SetFloat("RemainingFreeze", 0.0)
        state:SetString("Flag", "false")
        local leftover = rem_dt - rem_freeze
        state:SetFloat("RemainingCooldown", math.max(0.0, cooldown_s - leftover))
    end
end
