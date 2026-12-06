-- Local solo profile; independently written. Roll back this overlay for vanilla servers.
local grades={MIDDLE=2,HIGH=3,RARE=4,RARE1=4,RARE2=4,RARE3=4,LEGENDARY=5,MYTH=6,HEAVEN=7}
local categories={COMMON=1,CONSUME=1,MATERIAL=1,EQUIPMENT=2,WEAPON=2,ARMOR=2,ACCESSORY=2}
function GetSellPrice(itemLevel,itemGrade,priceCategory)
    local level=math.max(1,math.min(150,math.floor(tonumber(itemLevel) or 1)))
    return level*(grades[string.upper(tostring(itemGrade or ""))] or 1)*(categories[string.upper(tostring(priceCategory or ""))] or 0)
end
