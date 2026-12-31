-- Local solo profile; independently written. Roll back this overlay for vanilla servers.
local grades={MIDDLE=2,HIGH=3,RARE=4,RARE1=4,RARE2=4,RARE3=4,LEGENDARY=5,MYTH=6,HEAVEN=7}
local categories={COMMON=1,CONSUME=1,MATERIAL=1,EQUIPMENT=2,WEAPON=2,ARMOR=2,ACCESSORY=2}
function GetSellPrice(itemLevel,itemGrade,priceCategory)
    local raw=tonumber(itemLevel)
    if not raw or raw~=raw then
        raw=1
    end
    local level=math.floor(math.max(1,math.min(150,raw)))
    return level*(grades[string.upper(tostring(itemGrade or ""))] or 1)*(categories[string.upper(tostring(priceCategory or ""))] or 0)
end
