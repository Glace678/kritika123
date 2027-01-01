-- Included only after the original state binding and cleanup code has been verified.
-- This is a local presentation guard; it does not change collision or skill damage.
function HitFreezeForProjectile_OnUpdate(dt, actor, state, stage)
    local triggered = actor:GetString("IsProjectileHitFreeze") == "true"
    if triggered then actor:SetString("IsProjectileHitFreeze", "false") end

    local elapsed = state:GetFloat("PassedTime")
    if elapsed ~= elapsed or elapsed == math.huge or elapsed == -math.huge then elapsed = 0 end
    local dep = state:GetString("SpeedDependency")
    if dt ~= dt then dt = 0 end
    local step = math.min(0.05, math.max(0, dt))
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
        if rawSpeed <= 0 or duration <= 0 or rawSpeed ~= rawSpeed or duration ~= duration or rawSpeed == math.huge or duration == math.huge then return end
        actor:SetFloat(dep, math.min(1, math.max(__SPEED_MIN__, rawSpeed)))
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
    if nativeDuration ~= nativeDuration or elapsed >= math.min(nativeDuration, limit) then
        actor:SetFloat(dep, state:GetFloat("InitSpeed"))
        if changedSpeed and dep ~= "Speed" then actor:SetFloat("Speed", state:GetFloat("InitSpeed2")) end
        state:SetString("Flag", "false")
        state:SetFloat("PassedTime", -__COOLDOWN__)
        return
    end
    state:SetFloat("PassedTime", elapsed)
end
