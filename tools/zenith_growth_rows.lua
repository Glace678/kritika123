-- 【模块职责】在 Lua 5.1 跑同一成长模块，导出独立的 150 行整数值。
-- 【上游入口与下游输出】唯一输入为 ZenithGrowth.lua 路径；输出等级、攻击、生命三列。
-- 【线程模型与不变量】无写入，拒绝范围和整数类型边界，与 Java 表的输出格式相同。
-- 【安全修改指南（供人类与轻量 AI 阅读）】不抄写目标 CSV，而是每次实际运行 Lua。
local baseline = dofile(arg[1])
for _, bad in ipairs({0, -1, -2147483648, 1.5, math.huge, "1"}) do
    assert(not pcall(baseline, bad))
end
for level = 1, 150 do
    local attack, hp = baseline(level)
    io.write(string.format("%d,%d,%d\n", level, attack, hp))
end
