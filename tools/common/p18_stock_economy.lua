-- 只读普通经济公式：Python 调用方先核对白名单 SHA-256，原脚本只能看见数学环境。
-- 输入:用户自有解出的普通公式目录。输出:指定格点、无真实角色、无原作随机状态。
local root = assert(arg[1])
local env = {math={floor=math.floor, max=math.max, min=math.min}, string={find=string.find}}
-- 固定分位是模型输入，不采样、不推断游戏随机数。
env.Random = function() return 0.5 end
for _,name in ipairs({"PriceTable","GetPrice","GetDisassembleFee","Enhance","GetPartyExp","HowMuchGold",
                      "GetBackAttackDamageRate","GetCriticalDamageRate"}) do
    local path = root .. "/" .. name .. ".lua"
    local code
    if _VERSION == "Lua 5.1" then
        code = assert(loadfile(path))
        setfenv(code,env)
    else
        code = assert(loadfile(path, "t", env))
    end
    code()
end
local grades = {"LOW","MIDDLE","HIGH","RARE","RARE1","RARE2","RARE3","LEGENDARY","MYTH","HEAVEN"}
local level, step, grade
local item = {GetLevel=function() return level end, GetEnhanceLevel=function() return step end,
              GetEquipPart=function() return 0 end, GetGrade=function() return grade end}
local attributes = {BackAtkDmgRate=1.3,CriticalDamageRate=1.6,CriticalDamageRatePlusToMonster=0.15}
local hero = {GetInt=function(_,key) assert(key=="Gold");return 80+2*level end,
              GetObjectType=function() return "PLAYER" end, GetTeam=function() return "PLAYER" end,
              HasStatus=function() return false end, GetFloat=function(_,key) return assert(attributes[key],key) end}
local dummy = {GetObjectType=function() return "NPC" end, GetRank=function() return "NORMAL" end,
               HasBuff=function() return false end}
for lv=1,150 do
    level=lv
    for _,g in ipairs(grades) do
        grade=g
        for _,e in ipairs({0,7,15}) do
            step=e
            local values = {env.GetSellPrice(lv,g,"COMMON"),env.GetSellPrice(lv,g,"EQUIPMENT"),
              env.GetDisassembleFee("P18_neutral_item",lv,g),env.GetEnhanceFee(item),env.GetLightEnhanceFee(item),
              env.GetIncreaseLightEnhanceSuccessRate(item,{}),env.GetPartyExp(hero,1234,4),env.HowMuchGold(hero),
              env.GetBackAttackDamageRate(hero,dummy),env.GetCriticalDamageRate(hero,dummy)}
            io.write(lv,"\t",g,"\t",e)
            for _,v in ipairs(values) do io.write("\t",string.format("%.17g",v)) end
            io.write("\n")
        end
    end
end
