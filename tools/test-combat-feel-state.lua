-- Synthetic host calls the actual generated Lua 5.1 state callbacks.
dofile(arg[1])
local function host(initial)
    local o={values=initial or {}}
    function o:GetString(k) return tostring(self.values[k] or '') end
    function o:SetString(k,v) self.values[k]=v end
    function o:GetFloat(k) return tonumber(self.values[k]) or 0 end
    function o:SetFloat(k,v) self.values[k]=v end
    function o:HasParam(k) return self.values[k] ~= nil end
    return o
end
local function make(duration, speed)
    local a=host({AttackSpeed=1.2,Speed=1.4})
    local s=host({Duration=duration,PlaySpeed=speed,SpeedDependency='AttackSpeed',ChangeSpeedValue=0.2})
    HitFreezeForProjectile_OnBind(a,s,{})
    return a,s
end
for _,hz in ipairs({25,60,120,144,165,240}) do
    local a,s=make(1.0,0.1)
    for i=1,hz do
        a:SetString('IsProjectileHitFreeze','true')
        HitFreezeForProjectile_OnUpdate(1/hz,a,s,{})
        assert(a:GetFloat('AttackSpeed') >= 0.05)
    end
    HitFreezeForProjectile_OnUnbind(a,s,{})
    assert(a:GetFloat('AttackSpeed')==1.2 and a:GetFloat('Speed')==1.4)
end
for _,duration in ipairs({0.02,0.06,0.13,1.0}) do
    local a,s=make(duration,1.0)
    a:SetString('IsProjectileHitFreeze','true')
    local ticks=0
    repeat
        HitFreezeForProjectile_OnUpdate(0.001,a,s,{})
        ticks=ticks+1
    until s:GetString('Flag')~='true' or ticks>100
    assert(ticks<=81)
    assert(a:GetFloat('AttackSpeed')==1.2 and a:GetFloat('Speed')==1.4)
    a:SetString('IsProjectileHitFreeze','true')
    HitFreezeForProjectile_OnUpdate(0.001,a,s,{})
    assert(s:GetString('Flag')~='true')
end
local a,s=make(0,0)
a:SetString('IsProjectileHitFreeze','true')
HitFreezeForProjectile_OnUpdate(0.01,a,s,{})
assert(a:GetFloat('AttackSpeed')==1.2)
print('state_lifecycle_ok')
