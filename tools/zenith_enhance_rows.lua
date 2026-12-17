-- 【模块职责】使用与覆盖层相同的 Lua 5.1 入口输出界面价格、充能和未取整概率。
-- 【上游入口与下游输出】由 zenith_enhance_parity.py 指定已核对的本地公式文件，逐行写 TSV。
-- 【线程模型与不变量】不模拟扣款、不调用游戏、不使用随机数。所有无效请求必须得到 nil。
-- 【安全修改指南（供人类与轻量 AI 阅读）】保持旧二参数对照，特别核对第十一至十八次尝试。
local formula = assert(arg[1])
dofile(formula)
for _, case in ipairs({{-1, 0}, {15, 0}, {0, -1}, {0, 101}, {1.5, 1}, {1, 0.5}}) do
    assert(SoloZenithEnhanceChance(case[1], case[2]) == nil)
    assert(SoloZenithEnhanceCharge(case[1], case[2]) == nil)
    assert(SoloEnhanceChanceBasisPoints(case[1], case[2], true) == nil)
end
for level = 0, 14 do
    local item = {}
    function item:GetLevel()
        return 30
    end
    function item:GetEnhanceLevel()
        return level
    end
    assert(GetLightEnhanceFee(item) == GetEnhanceFee(item))
    for misses = 0, 18 do
        local raw = SoloZenithEnhanceChance(level, misses)
        local charge = SoloZenithEnhanceCharge(level, misses)
        local shown = SoloEnhanceChanceBasisPoints(level, misses, true)
        local old = SoloEnhanceChanceBasisPoints(level, misses)
        io.write(string.format("%d\t%d\t%.17g\t%.17g\t%d\t%d\t%d\n",
            level, misses, raw, charge, shown, old, GetEnhanceFee(item)))
    end
end
