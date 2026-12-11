-- Run under a real Lua 5.1 interpreter. These stand-ins implement host calls, not the game engine.
local root=assert(arg[1])..'/Common/Script/States/'
for _,p in ipairs({'StandStun.lua','Monster/ChangeActionByAirCombo.lua','AirHitSlowMotion.lua','SetShieldStateForBossPhase.lua'}) do
    dofile(root..p)
end
local function host(values)
    local h={v=values or {}}
    function h:HasParam(k) return self.v[k]~=nil end
    function h:GetString(k) return tostring(self.v[k] or '') end
    function h:SetString(k,v) self.v[k]=v end
    function h:GetInt(k) return tonumber(self.v[k]) or 0 end
    h.GetFloat=h.GetInt
    function h:SetInt(k,v) self.v[k]=v end
    h.SetFloat=h.SetInt
    function h:GetSerial() return 10 end
    return h
end
for _,hz in ipairs({60,120,144,240}) do
    local a=host({AirComboNum=0,HitRecoverySpeed=1,FallingSpeed=1})
    local s=host({ActionId='NormalFollowUp',SpeedRate=0.5,MotionStartTime=0.2,Time=0.15})
    local phase=false;local armor=false;local transitions=0;local rateCalls={}
    local stage={ChangeAction=function(self,serial,id)
        assert(serial==10 and id=='NormalFollowUp');transitions=transitions+1
    end}
    function EnableShieldState(st,ac,kind) assert(st==stage and ac==a and kind=='SUPERARMOR');armor=true end
    function DisableShieldState(st,ac,kind) assert(st==stage and ac==a and kind=='SUPERARMOR');armor=false end
    function AI_TypeBlocks_EnablePhase(ac) assert(ac==a);phase=true end
    function AI_TypeBlocks_DisenablePhase(ac) assert(ac==a);phase=false end
    function SetStatusDeltaProcess(st,serial,key,value,seconds)
        assert(st==stage and serial==10 and value==0.5 and seconds==0.15 and not rateCalls[key]);rateCalls[key]=true
    end
    StandStun_OnBind(a,s,stage);assert(a:GetString('StandStun')=='true')
    SetShieldStateForBossPhase_OnBind(a,s,stage);assert(phase and armor)
    ChangeActionByAirCombo_OnBind(a,s,stage);AirHitSlowMotion_OnBind(a,s,stage)
    for i=1,hz do
        if i==2 then a:SetInt('AirComboNum',1) end
        if i==hz-1 then a:SetInt('AirComboNum',2) end
        ChangeActionByAirCombo_OnUpdate(1/hz,a,s,stage)
        AirHitSlowMotion_OnUpdate(1/hz,a,s,stage)
        StandStun_OnUpdate(1/hz,a,s,stage);SetShieldStateForBossPhase_OnUpdate(1/hz,a,s,stage)
    end
    assert(transitions==2 and rateCalls.HitRecoverySpeed and rateCalls.FallingSpeed)
    SetShieldStateForBossPhase_OnUnbind(a,s,stage);StandStun_OnUnbind(a,s,stage)
    assert(not armor and not phase and a:GetString('StandStun')=='false')
end
print('PASS: four original actor callbacks at 60,120,144,240 Hz; host double, not native renderer')
