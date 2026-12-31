-- 【模块职责】单机六乘区的 Lua 5.1 数值镜像，独立纯函数，不向原版全局表安装替换。
-- 【上游入口与下游输出】传入已确认的面板、技能段、姿态及同级表参数；返回各段系数与取整伤害。
-- 【线程模型与不变量】面板投影不代表实际战斗已接纳角色；无隐式随机源，每次只消费调用方给定的一次暴击抽样；不使用客户端报伤。
-- 【安全修改指南（供人类与轻量 AI 阅读）】修改后用 verify-overlay-parity.py 的专用审计模式核对真实 Java。
local function finite(number)
    assert(type(number) == "number" and number == number and math.abs(number) < math.huge)
    return number
end

local function attackPower(player)
    local base = finite(player.attack)
    local physical = finite(player.physical)
    local magical = finite(player.magical)
    if physical > 0 and magical > 0 then
        base = math.max(physical, magical) + 0.15 * math.min(physical, magical)
    end
    local tier = finite(player.tier) * finite(player.tierRate)
    local result = finite(base * (1 + finite(player.gain)) + tier + finite(player.fixed))
    assert(result > 0)
    return result
end

local function armorScale(level, defense, penetration, basis)
    assert(finite(level) >= 1 and finite(basis) > 0)
    local half = 450 + 38 * level + 1.45 * level * level
    local remaining = basis / finite(basis + math.max(0, finite(penetration)))
    local armor = math.max(0, finite(defense)) * remaining
    return half / finite(half + armor)
end

local function rating(value, scale)
    assert(finite(scale.required) > 0)
    local result = finite(scale.base + (finite(value) / scale.required - 1) * scale.slope)
    return math.max(scale.lower, math.min(result, scale.upper))
end

local function critical(source, target, tables)
    local attack = rating(source.critical, tables.critical)
    local evade = rating(target.evade, tables.evade)
    local raw = math.max(0, finite(attack - evade + finite(source.criticalBonus)))
    local chance = raw
    if raw > 0.65 then
        chance = math.min(0.89999999999999991, 0.65 + 0.25 * math.tanh((raw - 0.65) / 0.30))
    end
    local bonus = finite(source.criticalDamage) - 1.5 + finite(source.monsterCritical)
    local total = math.max(0, finite(bonus + 1.5 * (raw - chance)))
    local limit = math.min(2.6499999999999995, 1.5 + 1.15 * (total / (total + 1.4)))
    return chance, limit
end

local function elementScale(values)
    local best = nil
    for _, pair in ipairs(values) do
        local net = finite(finite(pair.attack) - finite(pair.resistance))
        if not best or net > best then
            best = net
        end
    end
    if not best then
        return 1
    end
    if best < 0 then
        return 240 / (240 - best)
    end
    return 1 + best / (240 + 0.45 * best)
end

local function tactics(flags)
    local value = 1
    if flags.back then
        value = value + 0.14
    end
    if flags.counter then
        value = value + 0.18
    end
    if flags.air then
        value = value + 0.10
    end
    if flags.broken then
        value = value + 0.40
    end
    return value
end

local function evaluate(source, target, attack, tables, draw)
    assert(finite(draw) >= 0 and draw <= 1)
    local power = attackPower(source)
    local skill = finite(attack.skill)
    assert(skill > 0)
    local defense = armorScale(source.level, target.armor, source.penetration, tables.armor)
    local chance, limit = critical(source, target, tables)
    local factor = 1
    if draw < chance then
        factor = limit
    end
    local element = elementScale(attack.elements)
    local tactical = tactics(attack)
    local value = finite(power * skill * defense * factor * element * tactical)
    local minusRate = finite(target.damageMinusRate or 0)
    if minusRate > 1e-10 then
        value = finite(value * math.max(0, 1 - minusRate))
    end
    if attack.reduce then
        value = value * 0.1
    end
    if attack.guard then
        value = value * 0.01
    end
    assert(value >= 0 and value < 9007199254740992)
    return {
        power = power, skill = skill, defense = defense, criticalScale = factor, element = element,
        tactical = tactical, chance = chance, criticalLimit = limit, critical = draw < chance,
        amount = math.max(1, math.floor(value))
    }
end

return evaluate
