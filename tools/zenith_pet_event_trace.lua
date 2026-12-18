-- 【模块职责】在没有文件系统、时间、网络和游戏服务的 Lua 5.1 环境中，观察原脚本实际要求的动作。
-- 【上游入口与下游输出】zenith_pet_event_audit.py 先验 SHA，再从标准输入传入未经改写的原 Lua 文本。
-- 【线程模型与不变量】每次启动使用全新进程，指令数有硬上限；只提供一次取本人序号和一次切换动作。
-- 【安全修改指南（供人类与轻量 AI 阅读）】不得从动作名授予游戏效果；这里没有真实客户端或房间。
assert(_VERSION == "Lua 5.1", "requires Lua 5.1")
local script = io.read("*a")
assert(#script > 0 and #script <= 65536 and string.byte(script, 1) ~= 27, "expected pinned text source")
local chunk = assert(loadstring(script, "@EventOption_Pet.lua"))
local env = {}
setfenv(chunk, env)
local steps = 0

local function budget()
    steps = steps + 100
    assert(steps <= 40000, "instruction limit")
end

local function failUnknown()
    error("unexpected game capability")
end

local function restricted(methods)
    return setmetatable({}, {__index = function(_, name)
        local method = methods[name]
        if method == nil then
            failUnknown()
        end
        return method
    end, __newindex = failUnknown})
end

local function trace(name, serial)
    local reads = 0
    local calls = 0
    local seen = nil
    local actor = restricted({GetSerial = function()
        reads = reads + 1
        return serial
    end})
    local stage = restricted({ChangeAction = function(_, who, action)
        assert(who == serial and type(action) == "string", "wrong source")
        calls = calls + 1
        seen = action
    end})
    assert(type(env[name]) == "function", "callback absent")
    env[name](restricted({}), actor, restricted({}), stage)
    assert(reads == 1 and calls == 1 and seen == name, "unexpected callback contract")
    io.write(name, "\t", serial, "\t", reads, "\t", calls, "\t", seen, "\n")
end

debug.sethook(budget, "", 100)
chunk()
trace("Pet_Skill_BabyAngel_01", 41)
trace("Pet_Skill_GuardianAngel_01", 93)
debug.sethook()
