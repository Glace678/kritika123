-- In a solo installation GetSellPrice is the NPC sell fallback, not the price
-- schedule used by the server's salvage evaluator. Never change that global here.
local function isString(value)
    return value ~= nil and value == tostring(value)
end
local function has(id, fragment)
    if not isString(id) or not isString(fragment) then
        return false
    end
    return string.find(id, fragment) ~= nil
end
local function validLevel(level)
    local lv = tonumber(level)
    if not lv or (lv - lv) ~= 0 then
        return nil
    end
    local floored = math.floor(lv)
    if floored ~= lv then
        return nil
    end
    return floored
end
local function lookupNumber(tbl, key)
    if not tbl or key == nil then
        return nil
    end
    local val = tonumber(tbl[key])
    if not val or (val - val) ~= 0 then
        return nil
    end
    return val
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
        if units then
            local unitPrice = lookupNumber(CommonItemPrice, 1)
            if not unitPrice then return 1 end
            return math.max(1, math.floor(unitPrice) * units)
        end
    elseif has(id, "Treasure_Rg07") then
        return 6000
    elseif has(id, "TreasureBox") or has(id, "StageBox_RgEx_St07") then
        local price = lookupNumber(CommonItemPrice, validLevel(level))
        if not price then return 1 end
        return math.max(1, 10 * math.floor(price))
    elseif has(id, "CraftGamble") then
        local price = lookupNumber(CommonItemPrice, validLevel(level))
        if not price then return 1 end
        return math.max(1, math.floor(price))
    elseif has(id, "GoldGamble") or has(id, "LottoGamble") or has(id, "MedalGamble") then
        return 10
    end
    local lv = validLevel(level)
    if not lv or not isString(grade) then return 1 end
    local gradeRate = lookupNumber(ItemPriceRateByGrade, grade)
    local legendRate = lookupNumber(ItemPriceRateByGrade, "LEGENDARY")
    if not gradeRate or not legendRate or legendRate == 0 then return 1 end
    local base = 1
    if lv >= 65 and grade ~= "RARE" then
        local equipPrice = lookupNumber(EquipmentPrice, lv)
        if not equipPrice then return 1 end
        base = math.floor(equipPrice * legendRate * 1.2)
    end
    return math.max(1, math.floor(base / 1.2 * gradeRate / legendRate * 0.3))
end
