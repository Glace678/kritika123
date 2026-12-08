-- Actual original AI decision function, with deterministic synthetic world services.
dofile(arg[1])
dofile(arg[2])
function GetDistance2D(x,z,a,b) return math.sqrt((x-a)^2+(z-b)^2) end
function GetNpcAction(id,distance) return 'Attack_ReviewedFixture' end
function AI_TypeBlocks_DoAttackCheckBoard(self,id) return true end
function AI_TypeBlocks_SetDelay(self,key,base,failure) self:SetFloat(key,base) end
local function actor()
    local o={v={AiActionDelay=-0.1,AiIdleActionDelay=-0.1}}
    function o:GetFloat(k) return self.v[k] or 0 end
    function o:SetFloat(k,v) self.v[k]=v end
    function o:GetPosition() return {x=0,z=0} end
    function o:GetId() return 'synthetic-npc' end
    function o:GetSerial() return 7 end
    return o
end
local changes={}
local stage={ChangeAction=function(self,serial,id) changes[#changes+1]=id end}
for _,difficulty in ipairs({'NORMAL','CHALLENGE','MASTER','HELL','HERO'}) do
    local a=actor();local b=actor();local calls=0
    function Random() calls=calls+1;if calls==1 then return 0 end return 0.60 end
    local bonus=_G['AI_CLOSE_ACTIONDELAYBONUS_'..difficulty]
    local idle=_G['AI_CLOSE_IDLEACTIONCHANCE_'..difficulty]
    AI_TypeBlocks_ChangeAttackAction(stage,a,b,0.04,1,0.2,bonus,idle)
    local expected=0.60>idle and 'IdleStand' or 'Attack_ReviewedFixture'
    assert(changes[#changes]==expected)
    assert(a.v.AiActionDelay==0.2)
    a.v.AiActionDelay=1;a.v.AiIdleActionDelay=1
    AI_TypeBlocks_ChangeAttackAction(stage,a,b,0.04,0,0.2,bonus,idle)
    assert(math.abs(a.v.AiActionDelay-(1-0.04*bonus))<1e-12)
end
assert(AI_ACTIONFAILDELAY>=0.45 and AI_ACTIONFAILDELAY<=0.8)
print('ai_five_difficulties_ok')
