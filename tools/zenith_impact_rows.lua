-- 【模块职责】按列读入独立生成的 TSV，直接执行 Lua 5.1 镜像，输出逐击诊断值。
-- 【上游入口与下游输出】由 verify-overlay-parity.py 的专项模式启动；输出与 Java 同列的 TSV。
-- 【线程模型与不变量】每行独立构造快照；输出十七位有效数，不允许静默丢行或预先舍入。
-- 【安全修改指南（供人类与轻量 AI 阅读）】更新列约定时同步更新 Java 探针与 Python 独立计算。
assert(_VERSION == "Lua 5.1")
local evaluate = dofile(arg[1])
local input = assert(io.open(arg[2], "rb"))
local function flag(bits, weight)
    return math.floor(bits / weight) % 2 == 1
end

local function scale(values, base)
    return {
        required = values[base], base = values[base + 1], slope = values[base + 2],
        lower = values[base + 3], upper = values[base + 4]
    }
end

local function decode(line)
    local v = {}
    local count = 0
    for token in line:gmatch("[^\t\r\n]+") do
        v[count] = assert(tonumber(token))
        count = count + 1
    end
    assert(count == 36 or count == 37)
    local player = {
        level = v[1], attack = v[3], physical = v[4], magical = v[5], gain = v[6],
        tier = v[7], tierRate = v[8], fixed = v[9], penetration = v[12], critical = v[13],
        criticalBonus = v[15], criticalDamage = v[16], monsterCritical = v[17]
    }
    local target = {armor = v[11], evade = v[14], damageMinusRate = v[36]}
    local hit = {
        skill = v[10], back = flag(v[20], 1), counter = flag(v[20], 2), air = flag(v[20], 4),
        broken = flag(v[20], 8), guard = flag(v[20], 16), reduce = flag(v[20], 32), elements = {}
    }
    if v[22] > 0 then
        hit.elements[1] = {attack = v[18], resistance = v[19]}
    end
    if v[22] == 2 then
        hit.elements[2] = {attack = v[23], resistance = v[24]}
    end
    local tables = {armor = v[25], critical = scale(v, 26), evade = scale(v, 31)}
    return v[0], player, target, hit, tables, v[21]
end

local function reject(player, target, hit, tables, draw)
    local ok = pcall(evaluate, player, target, hit, tables, draw)
    assert(not ok)
end

local samples = 0
for line in input:lines() do
    local seed, player, target, attack, tables, draw = decode(line)
    local actual = evaluate(player, target, attack, tables, draw)
    local critical = 0
    if actual.critical then
        critical = 1
    end
    io.write(string.format(
        "%d\t%.17g\t%.17g\t%.17g\t%.17g\t%.17g\t%.17g\t%.17g\t%.17g\t%d\t%.0f\n",
        seed, actual.power, actual.skill, actual.defense, actual.criticalScale,
        actual.element, actual.tactical, actual.chance, actual.criticalLimit, critical, actual.amount))
    if samples == 0 then
        reject(player, target, attack, tables, 0 / 0)
        reject(player, target, attack, tables, -math.huge)
        reject(player, target, attack, tables, 1.0000000000000002)
        attack.skill = 1e308
        reject(player, target, attack, tables, draw)
        player.attack = 0 / 0
        reject(player, target, attack, tables, draw)
    end
    samples = samples + 1
end
input:close()
assert(samples >= 10000)
