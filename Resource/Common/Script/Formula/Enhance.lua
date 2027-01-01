-- 【模块职责】单机强化的费用、传统保底与拥有完整逐件账本时的充能概率。
-- 【上游入口与下游输出】现有三个客户端回调保持原签名。只有调用者明示账本模式才显示新斜率。
-- 【线程模型与不变量】只读参数；不访问文件或玩家状态。服务器负责抽取、扣款和最终结算。
-- 【安全修改指南（供人类与轻量 AI 阅读）】改变曲线必须同步 Java 并重跑 --zenith-enhance。
local function cap(n, low, high)
    local v = tonumber(n)
    if not v or v ~= v then
        v = 0
    end
    return math.floor(math.max(low, math.min(high, v)))
end

function GetEnhanceFee(item)
    if not item or item == true or item ~= item or tonumber(item) or tostring(item) == item then
        return 12
    end
    local lv = 1
    local e = 0
    if type then
        if type(item) ~= "table" then
            return 12
        end
        if type(item.GetLevel) == "function" then
            lv = cap(item:GetLevel(), 1, 150)
        end
        if type(item.GetEnhanceLevel) == "function" then
            e = cap(item:GetEnhanceLevel(), 0, 20)
        end
    else
        lv = cap(item:GetLevel(), 1, 150)
        e = cap(item:GetEnhanceLevel(), 0, 20)
    end
    return 10 + 2 * lv + 5 * e * e
end

function GetLightEnhanceFee(item)
    return GetEnhanceFee(item)
end

function GetIncreaseLightEnhanceSuccessRate(item, catalyst)
    return 0
end

-- The rates are long-run targets, not first-roll probabilities. Index 1 means +0 to +1.
local targets = {1, 0.96, 0.92, 0.88, 0.84, 0.80, 0.75, 0.55, 0.46, 0.38, 0.30, 0.22, 0.15, 0.11, 0.08}
local limits = {1, 2, 2, 2, 2, 2, 2, 3, 4, 4, 5, 7, 10, 13, 18}
-- High-tier +15..+19 curves: solo classic (SoloEconomy.java) and journal (EnhanceService.java).
local highTierSoloTargets = {0.065, 0.055, 0.045, 0.035, 0.025}
local highTierSoloLimits = {22, 26, 32, 41, 58}
local highTierJournalTargets = {0.030, 0.025, 0.020, 0.017, 0.015}
local highTierJournalLimits = {48, 58, 72, 85, 96}

local function attemptsRange(first, last, slope, acc)
    if last - first >= 4 then
        local mid = math.floor((first + last) / 2)
        local right = attemptsRange(mid + 1, last, slope, acc)
        return attemptsRange(first, mid, slope, right)
    elseif last == first then
        return 1 + math.max(0, 1 - first * slope) * acc
    elseif last == first + 1 then
        return 1 + math.max(0, 1 - first * slope) * (1 + math.max(0, 1 - last * slope) * acc)
    elseif last == first + 2 then
        return 1 + math.max(0, 1 - first * slope) * (
            1 + math.max(0, 1 - (first + 1) * slope) * (1 + math.max(0, 1 - last * slope) * acc)
        )
    else
        return 1 + math.max(0, 1 - first * slope) * (
            1 + math.max(0, 1 - (first + 1) * slope) * (
                1 + math.max(0, 1 - (first + 2) * slope) * (1 + math.max(0, 1 - last * slope) * acc)
            )
        )
    end
end

local function attempts(limit, slope)
    if limit <= 1 then
        return 1
    end
    if slope <= 0 then
        return limit
    end
    local last = math.min(limit - 1, math.floor(1 / slope))
    if last < 1 then
        return 1
    end
    return attemptsRange(1, last, slope, 1)
end

-- Split 64 bisections into equal halves to keep the call stack logarithmic.
-- Only the interval is propagated. This also runs in the loop-free offline subset.
local function bracket(goal, limit, bounds, depth)
    if depth > 0 then
        local first = bracket(goal, limit, bounds, depth - 1)
        return bracket(goal, limit, first, depth - 1)
    end
    local lo = bounds[1]
    local hi = bounds[2]
    local mid = (lo + hi) / 2
    if attempts(limit, mid) > goal then
        return {mid, hi}
    end
    return {lo, mid}
end

local function validIndex(value, maximum)
    if not value or tonumber(value) ~= value or value - value ~= 0 then
        return false
    end
    if value < 0 or math.floor(value) ~= value then
        return false
    end
    if maximum and value > maximum then
        return false
    end
    return true
end

local function journalTarget(level)
    if level <= 14 then
        return targets[level + 1]
    end
    return highTierJournalTargets[level - 14]
end

local function journalLimit(level)
    if level <= 14 then
        return limits[level + 1]
    end
    return highTierJournalLimits[level - 14]
end

local function prdChance(target, limit, misses)
    if misses >= limit - 1 then
        return 1
    end
    local bounds = bracket(1 / target, limit, {0, 1}, 6)
    local slope = (bounds[1] + bounds[2]) / 2
    return math.min(1, (misses + 1) * slope)
end

function SoloZenithEnhanceChance(level, misses)
    if not validIndex(level, 19) or not validIndex(misses) then
        return nil
    end
    return prdChance(journalTarget(level), journalLimit(level), misses)
end

function SoloZenithEnhanceCharge(level, misses)
    if not validIndex(level, 19) or not validIndex(misses) then
        return nil
    end
    local threshold = journalLimit(level) - 1
    if threshold == 0 then
        return 1
    end
    return math.min(1, misses / threshold)
end

function SoloEnhanceChanceBasisPoints(level, misses, journal)
    if journal == true then
        local chance = SoloZenithEnhanceChance(level, misses)
        if not chance then
            return nil
        end
        return math.max(1, math.floor(10000 * chance + 0.5))
    end
    local lv = cap(level, 0, 20)
    if lv >= 15 then
        local index = math.min(lv, 19) - 14
        local limit = highTierSoloLimits[index]
        local chance = prdChance(highTierSoloTargets[index], limit, cap(misses, 0, limit - 1))
        return math.floor(10000 * chance + 0.5)
    end
    return cap(10000 - 420 * lv + 1000 * cap(misses, 0, 10), 1800, 10000)
end
