-- In a solo installation GetSellPrice is the NPC sell fallback, not the price
-- schedule used by the server's salvage evaluator. Never change that global here.
local function has(id, fragment)
    return string.find(id, fragment) ~= nil
end
local function eventTier(id, band, a, b, c, d, e)
    if has(id, band .. "_1") then return a end
    if has(id, band .. "_2") then return b end
    if has(id, band .. "_3") then return c end
    if has(id, band .. "_4") then return d end
    if has(id, band .. "_5") then return e end
end
function GetDisassembleFee(id, level, grade)
    if has(id, "Event_Halloween_TreasureBox_") then
        local units = eventTier(id, "15", 290,414,592,846,1208)
                   or eventTier(id, "30", 580,828,1182,1690,2414)
                   or eventTier(id, "40", 772,1104,1576,2252,3218)
                   or eventTier(id, "50", 966,1380,1970,2816,4022)
                   or eventTier(id, "60", 2318,3312,4730,6756,9652)
        if units then return math.floor(CommonItemPrice[1]) * units end
    elseif has(id,"Treasure_Rg07") then return 6000
    elseif has(id,"TreasureBox") or has(id,"StageBox_RgEx_St07") then return 10 * math.floor(CommonItemPrice[level])
    elseif has(id,"CraftGamble") then return math.floor(CommonItemPrice[level])
    elseif has(id,"GoldGamble") or has(id,"LottoGamble") or has(id,"MedalGamble") then return 10
    end
    local base = 1
    if level >= 65 and grade ~= "RARE" then
        base = math.floor(EquipmentPrice[level] * ItemPriceRateByGrade["LEGENDARY"] * 1.2)
    end
    return math.max(1, math.floor(base / 1.2 * ItemPriceRateByGrade[grade] / ItemPriceRateByGrade["LEGENDARY"] * 0.3))
end
