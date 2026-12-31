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

local function attempts(n, limit, slope)
    if n >= limit then
        return 1
    end
    local miss = math.max(0, 1 - n * slope)
    return 1 + miss * attempts(n + 1, limit, slope)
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
    if attempts(1, limit, mid) > goal then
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

function SoloZenithEnhanceChance(level, misses)
    if not validIndex(level, 14) or not validIndex(misses) then
        return nil
    end
    local index = level + 1
    local limit = limits[index]
    if misses >= limit - 1 then
        return 1
    end
    local bounds = bracket(1 / targets[index], limit, {0, 1}, 6)
    local slope = (bounds[1] + bounds[2]) / 2
    return math.min(1, (misses + 1) * slope)
end

function SoloZenithEnhanceCharge(level, misses)
    if not validIndex(level, 14) or not validIndex(misses) then
        return nil
    end
    local threshold = limits[level + 1] - 1
    if threshold == 0 then
        return 1
    end
    return math.min(1, misses / threshold)
end

function SoloEnhanceChanceBasisPoints(level, misses, journal)
    if journal == true then
        if validIndex(level, 14) then
            local chance = SoloZenithEnhanceChance(level, misses)
            if not chance then
                return nil
            end
            return math.floor(10000 * chance + 0.5)
        end
        if not validIndex(level, 20) then
            return nil
        end
    end
    return cap(10000 - 420 * cap(level, 0, 20) + 1000 * cap(misses, 0, 10), 1800, 10000)
end
