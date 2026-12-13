-- Local presentation host interface: never advances/cancels game states or casts.
local Impact = {}
local gate = setmetatable({}, {__mode = "k"})
local hold = {light=0.018, heavy=0.033, ["break"]=0.045, ex=0.060}
function Impact.confirmed(host, target, tier, now, horizontal, vertical)
    if not hold[tier] or not target or not host:isLocallyVisible(target) then return false end
    if now < (gate[target] or -1) then return false end
    gate[target] = now+0.155
    local d = math.max(0.001, math.sqrt(horizontal*horizontal+vertical*vertical))
    host:presentationHold(target, hold[tier])
    host:trail(target, tier, hold[tier]*2)
    for i=0,3 do
        local magnitude = math.exp(-3.1*i/4) * hold[tier]
        host:cameraOffset(i*0.016, horizontal/d*magnitude, vertical/d*magnitude*0.36)
    end
    return true
end
return Impact
