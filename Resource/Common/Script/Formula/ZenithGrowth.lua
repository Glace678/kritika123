-- 【模块职责】单机五段角色成长基准的 Lua 5.1 镜像，计算未叠加装备的标准攻击与生命。
-- 【上游入口与下游输出】由离线数值分析器显式加载；原客户端继续读服务端已发布的属性包。
-- 【线程模型与不变量】无副作用，不写原版全局表；70 级以上保持封顶基准。
-- 【安全修改指南（供人类与轻量 AI 阅读）】与 Java 相同的整数等级与锚点；不得擅自替换原版 PlayerStatus。
local bands = {
    {  1, 15,   85,   310,   1200,   4500 },
    { 16, 35,  350,  1280,   5000,  16500 },
    { 36, 55, 1400,  3950,  18000,  48000 },
    { 56, 65, 4200,  8200,  52000,  96000 },
    { 66, 70, 8800, 14500, 105000, 168000 },
}

local function interpolate(low, high, progress, exponent)
    local weight = (progress + progress ^ exponent) / 2
    return math.floor(low + (high - low) * weight + 0.5)
end

local function baseline(level)
    assert(type(level) == "number" and level >= 1 and level < math.huge and level == math.floor(level))
    local bounded = math.min(level, 70)
    for _, band in ipairs(bands) do
        if bounded <= band[2] then
            local progress = (bounded - band[1]) / (band[2] - band[1])
            local attack = interpolate(band[3], band[4], progress, 1.68)
            local hp = interpolate(band[5], band[6], progress, 1.75)
            return attack, hp
        end
    end
    error("Zenith growth is missing its last band")
end

return baseline
