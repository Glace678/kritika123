-- Local solo profile; all three entry points are present in the supplied local client.
local function cap(n,low,high) return math.max(low,math.min(high,math.floor(tonumber(n) or 0))) end
function GetEnhanceFee(item)
    local lv=cap(item:GetLevel(),1,150)
    local e=cap(item:GetEnhanceLevel(),0,20)
    return 10+2*lv+5*e*e
end
function GetLightEnhanceFee(item) return GetEnhanceFee(item) end
function GetIncreaseLightEnhanceSuccessRate(item,catalyst) return 0 end
function SoloEnhanceChanceBasisPoints(level,misses)
    return cap(10000-420*cap(level,0,20)+1000*cap(misses,0,10),1800,10000)
end
