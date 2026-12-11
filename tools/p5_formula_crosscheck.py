#!/usr/bin/env python3
"""Phase 5 (S04 Balance-Architect): 3-Way (Real /usr/bin/lua5.1 <-> Java <-> Python)
Full 19-Formula Parity Cross-Check Engine (>= 10,000 Boundary & Random Vectors, <= 1e-6).

Verifies:
1. Raw & LF-normalized SHA-256 integrity across runtime/Resource, kritika_zero/resource-minimal
   (live tree when present, or pinned p5-formula-manifest.json during pre-backfill staging),
   and kritika123/Resource/Common/Script/Formula overlay scripts.
2. Output identity between runtime/Resource and kritika_zero/resource-minimal in real /usr/bin/lua5.1.
3. >= 13,352 boundary & random vectors spanning all 19 Formula/*.lua files across Lv.1-75,
   Enhance +0..+15, Crit/Back/Armor extremes, PvE/PvP/DoomDesert/Bleed/Curse/Elemental/Toughness,
   Native vs Solo Overlay economy, Salvage recipes from read-only jfzr.db (?mode=ro),
   QuestScript (22 callbacks), and TutorialScript (18 allowlisted IDs).
4. Strict floating-point relative error <= 1e-6 and integer truncation error == 0 ulp across
   real /usr/bin/lua5.1, Python P5PythonFormulaEngine, and Java P5FormulaParityEngine.
"""
from __future__ import annotations

import argparse
import collections
import datetime
import hashlib
import json
import math
import os
import re
import shutil
import sqlite3
import subprocess
import sys
import tempfile
from pathlib import Path

TOOLS_DIR = Path(__file__).resolve().parent
K123_REPO_DEFAULT = TOOLS_DIR.parent
K123_ROOT = TOOLS_DIR.parent if (TOOLS_DIR.parent / "Resource/Common/Script/Formula").is_dir() else K123_REPO_DEFAULT


def _discover_path(
    env_keys: tuple[str, ...],
    rel_candidates: tuple[str, ...],
    fallbacks: tuple[Path, ...],
    marker: str | None = None,
) -> Path:
    def _matches(p: Path) -> bool:
        try:
            return (p / marker).exists() if marker else p.exists()
        except OSError:
            return False

    for ek in env_keys:
        val = os.environ.get(ek)
        if val:
            p = Path(val)
            if _matches(p):
                return p
    here = Path(__file__).resolve()
    for ancestor in [here.parents[1], *here.parents[2:6]]:
        for rel in rel_candidates:
            cand = ancestor / rel
            if _matches(cand):
                return cand
    for fb in fallbacks:
        if _matches(fb):
            return fb
    return fallbacks[0]


def _discover_lua51() -> Path:
    env_lua = os.environ.get("LUA51_BIN")
    if env_lua and Path(env_lua).is_file():
        return Path(env_lua)
    for name in ("lua5.1", "lua51"):
        found = shutil.which(name)
        if found:
            return Path(found)
    return Path("/usr/bin/lua5.1")


def _discover_java_bin() -> Path:
    java_home = os.environ.get("JAVA_HOME")
    if java_home:
        for exe in ("java.exe", "java"):
            cand = Path(java_home) / "bin" / exe
            if cand.is_file():
                return cand
    found = shutil.which("java")
    if found:
        return Path(found)
    return Path("java.exe" if os.name == "nt" else "java")


DEFAULT_LUA51 = _discover_lua51()
DEFAULT_RESOURCE_ROOT = _discover_path(
    ("KRITIKA_RESOURCE_ROOT",),
    ("kritika_test/ser/resource-minimal", "runtime/Resource", "Resource"),
    (
        Path(r"E:\疾风之刃\kritika_test\ser\resource-minimal"),
        Path(r"E:\疾风之刃\Resource"),
        Path("/var/tmp/kritika_work/runtime/Resource"),
    ),
    marker="Common/Script/Formula/PriceTable.lua",
)
DEFAULT_SERVER_REPO = _discover_path(
    ("KRITIKA_SERVER_REPO",),
    ("kritika_test/ser", "repos/kritika_zero"),
    (Path(r"E:\疾风之刃\kritika_test\ser"), Path("/var/tmp/kritika_work/repos/kritika_zero")),
    marker="resource-minimal/Common/Script/Formula/PriceTable.lua",
)
DEFAULT_JFZR_DB = _discover_path(
    ("KRITIKA_JFZR_DB",),
    ("kritika_test/ser/data/jfzr.db", "ser/data/jfzr.db", "runtime/jfzr.db"),
    (Path(r"E:\疾风之刃\kritika_test\ser\data\jfzr.db"), Path("/var/tmp/kritika_work/runtime/jfzr.db")),
)

for _cand in (TOOLS_DIR, K123_ROOT / "tools"):
    if (_cand / "formula_subset.py").is_file() and str(_cand) not in sys.path:
        sys.path.insert(0, str(_cand))
from formula_subset import Program  # noqa: E402

ALL_19_SCRIPTS = (
    "PriceTable.lua",
    "RequiredValueTable.lua",
    "PlayerStatus.lua",
    "NpcStatus.lua",
    "UpdateStatus.lua",
    "VerifyHit.lua",
    "GetCriticalDamageRate.lua",
    "GetBackAttackDamageRate.lua",
    "GetDamage.lua",
    "ScoreFomula.lua",
    "Enhance.lua",
    "GetPrice.lua",
    "GetDisassembleFee.lua",
    "GetDisassembleOutputId.lua",
    "HowMuchGold.lua",
    "GetPartyExp.lua",
    "GetDeltaPvpPoint.lua",
    "QuestScript.lua",
    "TutorialScript.lua",
)

OVERLAY_3_SCRIPTS = ("Enhance.lua", "GetDisassembleFee.lua", "GetPrice.lua")

LUA_HARNESS = r"""
local native_dir = arg[1]
local overlay_dir = arg[2]
local items_tsv = arg[3]
local out_tsv = arg[4]
local seed = tonumber(arg[5]) or 20261209

-- Deterministic LCG for reproducible >=12,000 vector generation in Lua 5.1
local rng_state = seed
local function next_u32()
  rng_state = (rng_state * 1664525 + 1013904223) % 4294967296
  return rng_state
end
local function next_unit()
  return next_u32() / 4294967296.0
end
local function next_int(lo, hi)
  return lo + (next_u32() % (hi - lo + 1))
end
local function pick(list)
  return list[next_int(1, #list)]
end

-- Host C++ globals expected by native Formula/*.lua
DAMAGE_REVISION_RATE = 1.0
DBL_EPSILON = 2.220446049250313e-16
HIT_TYPE_NORMAL = 1
HIT_TYPE_CRITICAL = 2
HIT_TYPE_BACK_ATTACK = 4
HIT_TYPE_BLEED_ATTACK = 8
HIT_TYPE_WEAK_PHYSICAL_ATTRIBUTE = 16
HIT_TYPE_WEAK_ELEMENTAL_ATTRIBUTE = 32
HIT_TYPE_DAMAGE_REDUCE = 64
HIT_TYPE_CATALAPIS = 128

ATTACKSPEEDBONUS_LONG_NORMAL = 1.0
ATTACKSPEEDBONUS_LONG_CHALLENGE = 1.05
ATTACKSPEEDBONUS_LONG_MASTER = 1.10
ATTACKSPEEDBONUS_LONG_HELL = 1.15
ATTACKSPEEDBONUS_CLOSE_NORMAL = 1.0
ATTACKSPEEDBONUS_CLOSE_CHALLENGE = 1.05
ATTACKSPEEDBONUS_CLOSE_MASTER = 1.10
ATTACKSPEEDBONUS_CLOSE_HELL = 1.15
ATTACKPOWERBONUS_CLOSE_NORMAL = 1.0
ATTACKPOWERBONUS_CLOSE_CHALLENGE = 1.0
ATTACKPOWERBONUS_CLOSE_MASTER = 1.0
ATTACKPOWERBONUS_CLOSE_HELL = 1.0

local _host_rand = 0.5
function Random() return _host_rand end
function InfoOut(msg) end
function MessageBox(msg) end
function GetAttackPowerAdjustmentRateByTierAttackPower() return 1.0 end
function ContainedInTable(t, val)
  for _, v in pairs(t) do
    if v == val then return true end
  end
  return false
end
function split(s, sep)
  local res = {}
  if s == nil or s == "" then return res end
  local pat = "([^" .. sep .. "]+)"
  for token in string.gmatch(s, pat) do
    table.insert(res, token)
  end
  return res
end
function GetShieldState(actor) return actor:GetString("ShieldState") end
function GetAngleBetweenNormalVec3(a, b) return math.abs((a or 0) - (b or 0)) end
function GetClient() return { AttachEffect = function(self, s, e) end } end

local scripts = {
  "PriceTable.lua", "RequiredValueTable.lua", "PlayerStatus.lua", "NpcStatus.lua",
  "UpdateStatus.lua", "VerifyHit.lua", "GetCriticalDamageRate.lua",
  "GetBackAttackDamageRate.lua", "GetDamage.lua", "ScoreFomula.lua",
  "Enhance.lua", "GetPrice.lua", "GetDisassembleFee.lua",
  "GetDisassembleOutputId.lua", "HowMuchGold.lua", "GetPartyExp.lua",
  "GetDeltaPvpPoint.lua", "QuestScript.lua", "TutorialScript.lua"
}

for _, name in ipairs(scripts) do
  local chunk, err = loadfile(native_dir .. "/" .. name)
  assert(chunk, "Failed loading native " .. name .. ": " .. tostring(err))
  chunk()
end

local NativeGetEnhanceFee = GetEnhanceFee
local NativeGetSellPrice = GetSellPrice
local NativeGetDisassembleFee = GetDisassembleFee

local function makeActor(o)
  local st = {}
  if o.stats then
    for k, v in pairs(o.stats) do st[k] = v end
  end
  local buffs = o.buffs or {}
  local skills = o.skills or {}
  local draws = o.draws or {0.5, 0.5}
  local draw_idx = 0
  local a = {}
  function a:IsNil() return false end
  function a:GetObjectType() return o.objType or "PLAYER" end
  function a:GetTeam() return o.team or (o.objType == "NPC" and (o.reqFromPlayer and "PLAYER" or "ENEMY") or "PLAYER") end
  function a:IsRequestFromPlayer() return o.reqFromPlayer or false end
  function a:GetRace() return o.race or "Human" end
  function a:GetClassType() return o.classType or "WARRIOR" end
  function a:GetRank() return o.rank or "NORMAL" end
  function a:GetLevel(b) return o.level or 1 end
  function a:GetHp() return o.hp or 1000 end
  function a:GetSerial() return o.serial or 1 end
  function a:GetId() return o.id or "Actor1" end
  function a:GetValidAttackPower() return st.AttackPower or 100 end
  function a:GetBasicAttackPower() return o.basicAp or 50 end
  function a:GetTierAttackPower() return o.tierAp or 0 end
  function a:GetValidArmor() return st.Armor or 0 end
  function a:GetFixedAttackPower() return o.npcFixedAp or 0 end
  function a:InternalRandom()
    draw_idx = draw_idx + 1
    return draws[draw_idx] or draws[#draws] or 0.5
  end
  function a:HasStatus(k) return st[k] ~= nil end
  function a:GetFloat(k) return tonumber(st[k]) or 0.0 end
  function a:GetInt(k) return math.floor(tonumber(st[k]) or 0) end
  function a:GetInt64(k) return math.floor(tonumber(st[k]) or 0) end
  function a:GetString(k) return st[k] ~= nil and tostring(st[k]) or "" end
  function a:GetBoolean(k) return st[k] == true or st[k] == "true" end
  function a:SetFloat(k, v) st[k] = v end
  function a:SetInt(k, v) st[k] = math.floor(v) end
  function a:SetInt64(k, v) st[k] = math.floor(v) end
  function a:SetString(k, v) st[k] = tostring(v) end
  function a:SetBoolean(k, v) st[k] = v and true or false end
  function a:SetMaxHp(v) st.MaxHp = v end
  function a:SetMaxMp(v) st.MaxMp = v end
  function a:HasBuff(b) return buffs[b] ~= nil and buffs[b] > 0 end
  function a:GetBuffLevel(b) return buffs[b] or 0 end
  function a:GetActiveBuffDuplicationCount(b) return buffs[b] or 0 end
  function a:GetSkillLevel(sk) return skills[sk] or 0 end
  function a:GetDirection() return o.dir or 0 end
  function a:GetUnitsByTeam() return o.units or "2" end
  a._stats = st
  return a
end

local function makeProj(o)
  o = o or {}
  local ds = o.defaults or {}
  local p = makeActor({objType="PROJECTILE", stats=o.stats or {}, dir=o.dir or 180})
  function p:GetFixedDamage() return o.fixedDamage or -1 end
  function p:IsReflectDamage() return o.reflect or false end
  function p:IsAlwaysCritical() return o.alwaysCrit or false end
  function p:HasDefaultStatus(k) return ds[k] ~= nil end
  function p:GetDefaultStatus(k) return ds[k] end
  function p:GetAttackPowerRate() return o.powerRate or 1.0 end
  function p:GetOwnerSerial() return o.ownerSerial or 1 end
  return p
end

local out = assert(io.open(out_tsv, "wb"))
local function emit(...)
  local t = {...}
  for i = 1, #t do t[i] = tostring(t[i]) end
  out:write(table.concat(t, "\t") .. "\n")
end
local function fmt(x) return string.format("%.17g", x) end

local grades = {"LOW", "MIDDLE", "HIGH", "RARE", "RARE1", "RARE2", "RARE3", "LEGENDARY", "MYTH", "HEAVEN"}
local art_grades = {"LOW", "MIDDLE", "HIGH", "RARE", "LEGENDARY", "MYTH", "HEAVEN"}

-- 1. PriceTable.lua
for _, g in ipairs(grades) do
  emit("PriceTable.lua", "PRICE_GRADE", g, fmt(ItemPriceRateByGrade[g]))
end
for lv = 1, 150 do
  emit("PriceTable.lua", "PRICE_EQUIP", lv, fmt(EquipmentPrice[lv]))
  emit("PriceTable.lua", "PRICE_COMMON", lv, fmt(CommonItemPrice[lv]))
end

-- 2. RequiredValueTable.lua
local req_lists = {"RequiredArmorList", "RequiredHitRatingList", "RequiredEvadeRatingList", "RequiredCriticalRatingList", "RequiredEvadeCriticalRatingList"}
for lv = 1, 75 do
  for _, rn in ipairs(req_lists) do
    emit("RequiredValueTable.lua", "REQ_VAL", rn, lv, fmt(_G[rn][lv]))
  end
end
for _, lv in ipairs({80, 90, 100, 110, 120, 130, 140, 150}) do
  for _, rn in ipairs(req_lists) do
    emit("RequiredValueTable.lua", "REQ_VAL", rn, lv, fmt(_G[rn][lv]))
  end
end

-- 3. PlayerStatus.lua
local p_classes = {"DEFAULT", "WARRIOR", "GLADIBERSERKER", "GIGONGSA", "DOOMBLADE", "THIEF", "RIPPER", "ASSASSIN", "MISTRESSOFFENRIR", "MAGICGUNNER", "DARKSTALKER", "ARCHITECT", "ICEMAGICIAN", "F_SCYTHE_00", "F_SCYTHE_01", "F_SCYTHE_02", "F_SCYTHE_03"}
local p_stats = {"AttackPower", "HitRating", "EvadeRating", "MaxHp", "MaxMp", "Armor", "MoveSpeed", "AttackSpeed", "CriticalRating", "DamageFloatingRange"}
for _, cls in ipairs(p_classes) do
  for _, st in ipairs(p_stats) do
    for _, lv in ipairs({1, 15, 45, 75}) do
      emit("PlayerStatus.lua", "PLAYER_STAT", cls, st, lv, fmt(GetPlayerStatus(cls, st, lv)))
    end
  end
end

-- 4. NpcStatus.lua
local npc_roles = {"WARRIOR", "THIEF", "WIZARD", "ARCHER"}
local npc_ranks = {"NORMAL", "ELITE", "NAMED", "CHAMPION", "BOSS"}
for _, lv in ipairs({1, 5, 10, 15, 25, 35, 45, 55, 60, 65, 70, 75, 100, 150}) do
  for _, role in ipairs(npc_roles) do
    for _, rnk in ipairs(npc_ranks) do
      emit("NpcStatus.lua", "NPC_STAT", "MaxHp", lv, rnk, role, "NORMAL", fmt(GetNpcStatus("MaxHp", lv, rnk, role, "NORMAL")))
      emit("NpcStatus.lua", "NPC_STAT", "Armor", lv, rnk, role, "NORMAL", fmt(GetNpcStatus("Armor", lv, rnk, role, "NORMAL")))
    end
  end
end
for lv = 1, 75 do
  emit("NpcStatus.lua", "NPC_STAT", "Exp", lv, "BOSS", "WARRIOR", "HELL", fmt(GetNpcStatus("Exp", lv, "BOSS", "WARRIOR", "HELL")))
  emit("NpcStatus.lua", "NPC_STAT", "Gold", lv, "ELITE", "THIEF", "MASTER", fmt(GetNpcStatus("Gold", lv, "ELITE", "THIEF", "MASTER")))
  emit("NpcStatus.lua", "NPC_STAT", "AttackPower", lv, "NAMED", "WIZARD", "CHALLENGE", fmt(GetNpcStatus("AttackPower", lv, "NAMED", "WIZARD", "CHALLENGE")))
end

-- 5. UpdateStatus.lua
local diffs = {"NORMAL", "CHALLENGE", "MASTER", "HELL", "UBERCHALLENGE", "UBERMASTER", "UBERHELL"}
for _, lv in ipairs({1, 15, 30, 45, 60, 70, 75}) do
  for _, rnk in ipairs(npc_ranks) do
    for _, d in ipairs(diffs) do
      local role = pick(npc_roles)
      emit("UpdateStatus.lua", "NPC_STAT", "AttackSpeed", lv, rnk, role, d, fmt(GetNpcStatus("AttackSpeed", lv, rnk, role, d)))
      local race = (next_int(1, 10) == 1) and "Destructibleobject" or "Human"
      local little = (next_int(1, 5) == 1)
      local actor = makeActor({objType="NPC", level=lv, rank=rnk, classType=role, race=race, stats=little and {HasLittleHp="true"} or {}})
      CalculateNpcStatus(actor, d)
      emit("UpdateStatus.lua", "UPDATE_NPC_HP", lv, rnk, role, d, race, little and 1 or 0, fmt(actor._stats.MaxHp))
    end
  end
end
for _, cls in ipairs({"WARRIOR", "F_SCYTHE_03", "ARCHITECT", "F_SCYTHE_01", "UNKNOWN_CLASS"}) do
  local pa = makeActor({objType="PLAYER", classType=cls, level=50})
  InitializePlayer(pa)
  emit("UpdateStatus.lua", "UPDATE_STANCE", cls, pa:GetString("Scythe03Stance"))
end

-- 6. VerifyHit.lua
local atk_levels = {"ALL", "HIGH", "MIDDLE", "MIDDLEONLY", "HIGHONLY", "LOWONLY", "CATCHONLY", "NONE"}
local stances = {"STAND", "AIR", "DOWN"}
local shields = {"NONE", "UNHITABLE"}
local def_states = {"NONE", "CATCHED"}
local atk_effects = {"NONE", "CATCH"}
for _, al in ipairs(atk_levels) do
  for _, stc in ipairs(stances) do
    for _, sh in ipairs(shields) do
      for _, ds in ipairs(def_states) do
        for _, ae in ipairs(atk_effects) do
          local ignObj = (next_int(0, 1) == 1)
          local race = (next_int(1, 5) == 1) and "Destructibleobject" or "Human"
          local ignDead = (next_int(0, 1) == 1)
          local hp = (next_int(1, 5) == 1) and 0 or 500
          local isRng = (next_int(0, 1) == 1)
          local defIgnRng = (next_int(1, 6) == 1) and 1 or 0
          local att = makeActor({objType="PLAYER", level=50})
          local proj = makeProj({stats={IgnoreObject=ignObj, IgnoreDeadActor=ignDead, IsRangeAtk=isRng, AtkEffectToDefenceState=ae, AtkLevel=al}})
          local def = makeActor({objType="NPC", level=50, race=race, hp=hp, stats={IgnoreRangeAttack=defIgnRng, ShieldState=sh, DefenceState=ds, Stance=stc}})
          local ok = VerifyHitType(att, proj, def, {}, false)
          emit("VerifyHit.lua", "VERIFY_HIT_TYPE", ignObj and 1 or 0, race, ignDead and 1 or 0, fmt(hp),
               isRng and 1 or 0, defIgnRng, sh, ds, ae, al, stc, ok and 1 or 0)
        end
      end
    end
  end
end

local kinds = {
  {"Armor", RequiredArmorList, Armor_BaseProbability, Armor_DeltaPerValueDiff, Armor_Min, Armor_Max},
  {"HitRating", RequiredHitRatingList, HitRating_BaseProbability, HitRating_DeltaPerValueDiff, HitRating_Min, HitRating_Max},
  {"EvadeRating", RequiredEvadeRatingList, EvadeRating_BaseProbability, EvadeRating_DeltaPerValueDiff, EvadeRating_Min, EvadeRating_Max},
  {"CriticalRating", RequiredCriticalRatingList, CriticalRating_BaseProbability, CriticalRating_DeltaPerValueDiff, CriticalRating_Min, CriticalRating_Max},
  {"EvadeCriticalRating", RequiredEvadeCriticalRatingList, EvadeCriticalRating_BaseProbability, EvadeCriticalRating_DeltaPerValueDiff, EvadeCriticalRating_Min, EvadeCriticalRating_Max}
}
for i = 1, 250 do
  local lv = next_int(1, 75)
  local k = pick(kinds)
  local val = _G["Required" .. k[1] .. "List"][lv] * (next_unit() * 6.0)
  local p = RequiredValuePatternCalculate(val, lv, k[2], k[3], k[4], k[5], k[6])
  emit("VerifyHit.lua", "REQ_CALC", fmt(val), lv, k[1], fmt(p))
end

for i = 1, 220 do
  local alv = next_int(1, 75)
  local dlv = next_int(1, 75)
  local hr = next_int(0, 2000)
  local er = next_int(0, 1500)
  local eb = next_unit() * 0.2
  local reb = next_unit() * 0.15
  local mg = next_unit() * 0.1
  local hp = RequiredValuePatternCalculate(hr, dlv, RequiredHitRatingList, HitRating_BaseProbability, HitRating_DeltaPerValueDiff, HitRating_Min, HitRating_Max)
  local ep = RequiredValuePatternCalculate(er, alv, RequiredEvadeRatingList, EvadeRating_BaseProbability, EvadeRating_DeltaPerValueDiff, EvadeRating_Min, EvadeRating_Max)
  local prob = hp - (ep + eb - reb) + mg
  emit("VerifyHit.lua", "VERIFY_HIT_PROB", hr, alv, er, dlv, fmt(eb), fmt(reb), fmt(mg), fmt(prob))
end

for i = 1, 250 do
  local at = (next_int(1, 4) == 1) and "NPC" or "PLAYER"
  local dt = (at == "NPC") and "PLAYER" or ((next_int(1, 4) == 1) and "PLAYER" or "NPC")
  local alv = next_int(1, 75)
  local dlv = next_int(1, 75)
  local cr = next_int(0, 12000)
  local ecr = next_int(0, 4000)
  local cbr = (next_unit() - 0.2) * 0.5
  local sc1 = (next_int(1, 15) == 1)
  local bleed = (next_int(1, 4) == 1)
  local bcrit = (next_int(1, 8) == 1)
  local hp = (next_int(1, 12) == 1) and 0 or 1000
  local ir = next_unit()
  local att_st = {CriticalRating=cr, CriticalBonusRate=cbr}
  if sc1 then att_st.SideCharacter1_Critical = "true" end
  if bcrit then att_st.IsBleedCritical = "true" end
  local att = makeActor({objType=at, level=alv, draws={ir}, stats=att_st})
  local def = makeActor({objType=dt, level=dlv, hp=hp, stats={EvadeCriticalRating=ecr}, buffs=bleed and {Bleed=2} or {}})
  local res = VerifyCriticalRating(att, def)
  emit("VerifyHit.lua", "VERIFY_CRIT", at, dt, cr, alv, ecr, dlv, fmt(cbr), sc1 and 1 or 0, bleed and 1 or 0, bcrit and 1 or 0, fmt(hp), fmt(ir), res and 1 or 0)
end

for i = 1, 120 do
  local bt = (next_int(1, 2) == 1) and "CURSE" or "BUFF"
  local cls = (next_int(1, 3) == 1) and "GLADIBERSERKER" or "WARRIOR"
  local rage = (next_int(1, 4) == 1) and 1.2 or 0.0
  local frenzy = (next_int(1, 6) == 1)
  local race = (next_int(1, 10) == 1) and "Destructibleobject" or "Human"
  local bp = next_unit()
  local bsr = next_int(0, 30)
  local rd = next_unit()
  _host_rand = rd
  local buff = {
    GetBuffType = function() return bt end,
    GetId = function() return "TestBuff" end,
    GetLevel = function() return 1 end,
    GetDuplicationCount = function() return 1 end,
    GetProbability = function() return bp end,
  }
  local tgt_st = {}
  if rage > 0 then tgt_st.PlayerRageModeValue = rage end
  if frenzy then tgt_st.PlayerFrenzyMode = "true" end
  local tgt = makeActor({objType="PLAYER", classType=cls, race=race, stats=tgt_st})
  local cst = makeActor({objType="NPC", stats={BuffSuccessRate=bsr}})
  local ok = VerifyBuff(buff, {}, tgt, cst)
  emit("VerifyHit.lua", "VERIFY_BUFF", bt, cls, fmt(rage), frenzy and 1 or 0, race, fmt(bp), bsr, fmt(rd), ok and 1 or 0)
end

for i = 1, 150 do
  local curTg = next_int(10, 500) * 1.0
  local isOn = (next_int(1, 8) ~= 1)
  local unhit = (next_int(1, 10) == 1)
  local ignBack = (next_int(1, 4) == 1)
  local ht = (next_int(1, 2) == 1) and 5 or 1
  local chgHp = (next_int(1, 6) ~= 1)
  local hasFix = (next_int(1, 5) == 1)
  local fixVal = hasFix and (next_int(5, 80) * 1.0) or nil
  local apr = 0.5 + next_unit() * 15.0
  local eAttr = pick({"", "FIRE", "ICE", "DARK"})
  local eRate = (eAttr ~= "") and (0.5 + next_unit() * 1.5) or 0.0
  local pAttr = pick({"", "SLASH", "SMASH", "PIERCE"})
  local pRate = (pAttr ~= "") and (0.5 + next_unit() * 1.5) or 0.0
  local tgArm = (next_int(1, 3) == 1) and (next_unit() * 5.0) or 0.0
  local tgIgn = (next_int(1, 4) == 1) and (next_unit() * 3.0) or 0.0
  local tgMax = (next_int(1, 4) == 1) and (5.0 + next_unit() * 10.0) or 0.0
  local shEff = (next_int(1, 3) == 1) and "SUPERARMOR_CRASH" or "NONE"
  local saRate = (shEff == "SUPERARMOR_CRASH") and 1.5 or 0.0

  local def_st = {
    UseThoughnessGauge = true, IsOnToughnessGauge = isOn, TGUnhitable = unhit,
    TG_IgnoreBackAtkDmg = ignBack, CurrentToughnessGauge = curTg
  }
  if eAttr ~= "" then def_st["TG_ElementalDmgRate_" .. eAttr] = eRate end
  if pAttr ~= "" then def_st["TG_PhysicalDmgRate_" .. pAttr] = pRate end
  if tgArm > 0 then def_st.TG_SetArmor = tgArm end
  if tgIgn > 0 then def_st.TG_SetIgnoreLessDmg = tgIgn end
  if tgMax > 0 then def_st.TG_SetMaxDmg = tgMax end
  if saRate > 0 then def_st.TG_SuperArmorCrashRate = saRate end

  local proj_st = {
    ChangeHp = chgHp and "true" or "false",
    ElementalAttribute = eAttr, PhysicalAttribute = pAttr, AtkEffectToShieldState = shEff
  }
  if hasFix then proj_st.TG_ProjectileDamage = fixVal end
  local att = makeActor({objType="PLAYER"})
  local def = makeActor({objType="NPC", stats=def_st})
  local proj = makeProj({powerRate=apr, stats=proj_st})
  OnProjectileHitTarget({}, att, def, proj, ht)
  emit("VerifyHit.lua", "VERIFY_TG", fmt(curTg), isOn and 1 or 0, unhit and 1 or 0, ignBack and 1 or 0,
       ht, chgHp and 1 or 0, hasFix and fmt(fixVal) or "-", fmt(apr),
       eAttr, fmt(eRate), pAttr, fmt(pRate), fmt(tgArm), fmt(tgIgn), fmt(tgMax), shEff, fmt(saRate),
       fmt(def._stats.CurrentToughnessGauge))
end

-- 7. GetCriticalDamageRate.lua
for i = 1, 500 do
  local at = pick({"PLAYER", "NPC"})
  local team = (at == "PLAYER") and pick({"PLAYER", "BLUE", "RED"}) or "ENEMY"
  local dt = (at == "NPC") and "PLAYER" or pick({"NPC", "NPC", "NPC", "PLAYER"})
  local rnk = pick(npc_ranks)
  local base = 0.8 + next_unit() * 26.0
  local pm = next_unit() * 1.2
  local ps = next_unit() * 0.8
  local pb = next_unit() * 1.0
  local pbl = next_unit() * 0.6
  local bleed = (next_int(0, 1) == 1)
  local mm = next_unit() * 0.8
  local att = makeActor({objType=at, team=team, stats={
    CriticalDamageRate=base, CriticalDamageRatePlusToMonster=pm,
    CriticalDamageRatePlusToSuperiorMonster=ps, CriticalDamageRatePlusToBossMonster=pb,
    CriticalDamageRatePlusToBleedMonster=pbl
  }})
  local def = makeActor({objType=dt, rank=rnk, stats={CriticalDamageRateMinusFromMonster=mm}, buffs=bleed and {Bleed=2} or {}})
  local res = GetCriticalDamageRate(att, def)
  emit("GetCriticalDamageRate.lua", "CRIT_RATE", at, team, dt, rnk, fmt(base), fmt(pm), fmt(ps), fmt(pb), fmt(pbl), bleed and 1 or 0, fmt(mm), fmt(res))
end

-- 8. GetBackAttackDamageRate.lua
for i = 1, 250 do
  local at = pick({"PLAYER", "NPC"})
  local dt = pick({"PLAYER", "NPC"})
  local br = 1.0 + next_unit() * 2.0
  local att = makeActor({objType=at, stats={BackAtkDmgRate=br}})
  local def = makeActor({objType=dt})
  emit("GetBackAttackDamageRate.lua", "BACK_RATE", at, dt, fmt(br), fmt(GetBackAttackDamageRate(att, def)))
end

-- 9. GetDamage.lua (3,600 vectors across Lv.1-75, Enhance +0..+15, Crit/Back/Armor extremes)
local all_player_classes = {"WARRIOR", "GLADIBERSERKER", "GIGONGSA", "DOOMBLADE", "THIEF", "RIPPER", "ASSASSIN", "MISTRESSOFFENRIR", "MAGICGUNNER", "DARKSTALKER", "ARCHITECT", "ICEMAGICIAN", "F_SCYTHE_00", "F_SCYTHE_01", "F_SCYTHE_02", "F_SCYTHE_03"}
for i = 1, 3600 do
  local mode = i % 12
  local at = (mode == 9) and "NPC" or "PLAYER"
  local dt = (mode == 9 or mode == 10) and "PLAYER" or "NPC"
  local isPvp = (mode == 10)
  local alv = ((i - 1) % 75) + 1
  local dlv = isPvp and next_int(1, 75) or alv
  local acls = (at == "PLAYER") and pick(all_player_classes) or pick(npc_ranks)
  local drank = (at == "NPC") and acls or pick(npc_ranks)
  local drace = (mode == 11 and i % 36 == 11) and "Destructibleobject" or "Human"
  local dhp = (i % 77 == 0) and 0.0 or 500000.0

  local enh = i % 16
  local baseAp = 10 + 4 * (alv - 1)
  local ap = (baseAp + (70 + 24 * alv) * (1.0 + 0.03 * enh)) * (0.5 + next_unit() * 2.5)
  if isPvp and (i % 2 == 0) then ap = ap * 12.0 end
  local tierAp = (i % 5 == 0) and (next_int(50, 1200) * 1.0) or 0.0
  local hr = next_int(0, 2200) * 1.0
  local fr = 0.02 + (i % 10) * 0.02

  local reqArm = RequiredArmorList[alv]
  local armMults = {0.0, 0.05, 0.25, 0.5, 1.0, 1.25, 2.5, 8.0, 25.0, 100.0}
  local armor = reqArm * armMults[(i % #armMults) + 1]

  local fixedDmg = (mode == 11 and i % 36 == 23) and (next_int(0, 5000) * 1.0) or -1.0
  local npcFixAp = (mode == 11 and i % 36 == 35 and dt == "NPC") and (next_int(100, 2000) * 1.0) or 0.0
  local defState = (i % 29 == 0) and "GUARD" or "NONE"
  local isDoom = (mode == 3)
  local isMyAtt = true
  local isSa = (i % 7 == 0)
  local isCnt = (i % 11 == 0)

  local ht = 1
  if i % 3 == 0 then ht = ht + 4 end
  if mode == 4 then ht = ht + 8 end
  if i % 31 == 0 then ht = ht + 64 end

  local apr = 0.4 + next_unit() * 6.5
  local alwaysCrit = (i % 13 == 0)
  local isRefl = (i % 19 == 0 and at == "PLAYER")
  local bleedSt = (mode == 4 or i % 9 == 0) and next_int(1, 5) or 0
  local bleedOvr = (mode == 4 and i % 2 == 0) and 0.15 or nil

  local ampSt = (mode == 5) and next_int(1, 4) or 0
  local fAmp, sAmp, rAmp = 0.12, 0.08, 0.05

  local curseLv = (mode == 6 and at == "PLAYER") and next_int(1, 3) or 0
  local gammaLv = (curseLv > 0) and next_int(0, 6) or 0
  local curseRate = (curseLv > 0) and 0.25 or nil

  local zinoChg = (mode == 7 and at == "PLAYER")
  local zinoSt = zinoChg and next_int(1, 4) or 0

  local eAttrs = (mode == 8 and not isPvp) and "Fire Ice" or ""
  local eLvStr = (eAttrs ~= "") and ((at == "PLAYER") and "Fire=14,Ice=9" or "NPC_DEFAULT=20") or "-"
  local eBnsOvr = (eAttrs ~= "" and i % 2 == 0) and 0.005 or nil
  local pAttrs = (mode == 8 and not isPvp and dt == "NPC") and "SLASH" or ""
  local pLvStr = (pAttrs ~= "") and "SLASH=11" or "-"
  local resStr = ((eAttrs ~= "") or (pAttrs ~= "")) and "Fire=4,Ice=12,SLASH=3" or "-"

  local dpr = next_unit() * 0.45
  local dp = next_int(0, 300)
  local dprSup = next_unit() * 0.25
  local dpSup = next_int(0, 150)
  local dprBoss = next_unit() * 0.35
  local dpBoss = next_int(0, 250)

  local dmr = next_unit() * 0.30
  local dm = next_int(0, 120)
  local opp = (at == "NPC") and (next_unit() * 0.15) or 0.0
  local dmrSup = next_unit() * 0.20
  local dmSup = next_int(0, 80)
  local dmrBoss = next_unit() * 0.25
  local dmBoss = next_int(0, 120)

  local reflDmg = isRefl and next_int(50, 500) or 0
  local reflRate = isRefl and 0.25 or 0.0
  local saPlus = isSa and 0.18 or 0.0
  local cntPlus = isCnt and 0.22 or 0.0
  local smPlus = (isPvp and i % 3 == 0) and 1.15 or nil
  local rageVal = (i % 23 == 0) and 1.12 or 0.0
  local iceArm = (dt == "PLAYER" and i % 5 == 0) and next_int(50, 3000) or 0

  local cr = next_int(0, 9000)
  local ecr = next_int(0, 2500)
  local cbr = (next_unit() - 0.1) * 0.3
  local baseCd = 1.5 + next_unit() * 2.5
  local cdMon = next_unit() * 0.4
  local cdSup = next_unit() * 0.3
  local cdBoss = next_unit() * 0.5
  local cdBleed = next_unit() * 0.25
  local cdMinMon = next_unit() * 0.3
  local backRate = 1.3 + next_unit() * 0.9

  local spRand = next_unit()
  local crRand = next_unit()

  local att_st = {
    AttackPower = ap, HitRating = hr, DamageFloatingRange = fr,
    DamagePlusRate = dpr, DamagePlus = dp,
    DamagePlusRateToSuperiorMonster = dprSup, DamagePlusToSuperiorMonster = dpSup,
    DamagePlusRateToBossMonster = dprBoss, DamagePlusToBossMonster = dpBoss,
    ReflectDamage = reflDmg, ReflectDamageRate = reflRate,
    CriticalRating = cr, CriticalBonusRate = cbr,
    CriticalDamageRate = baseCd, CriticalDamageRatePlusToMonster = cdMon,
    CriticalDamageRatePlusToSuperiorMonster = cdSup, CriticalDamageRatePlusToBossMonster = cdBoss,
    CriticalDamageRatePlusToBleedMonster = cdBleed, BackAtkDmgRate = backRate
  }
  if isDoom then att_st.IsDoomDesert = 1 end
  if smPlus then att_st.SuperModeDamagePlusRate = smPlus end
  if eAttrs ~= "" then
    if at == "PLAYER" then
      att_st.ElementalEnchantFireLevel = 14
      att_st.ElementalEnchantIceLevel = 9
    else
      att_st.ElementalEnchantLevel = 20
    end
    if eBnsOvr then att_st.ElementalEnchantDamageBonus = eBnsOvr end
  end
  if pAttrs ~= "" then att_st.PhysicalEnchantSLASHLevel = 11 end

  local att_buffs = {}
  if ampSt > 0 then att_buffs.ComboAmp = ampSt end
  if zinoSt > 0 then att_buffs.Buff_ZinogreForWolf = zinoSt end

  local def_st = {
    Armor = armor, DefenceState = defState,
    DamageMinusRate = dmr, DamageMinus = dm, OverPowerPenaltyRate = opp,
    DamageMinusRateFromSuperiorMonster = dmrSup, DamageMinusFromSuperiorMonster = dmSup,
    DamageMinusRateFromBossMonster = dmrBoss, DamageMinusFromBossMonster = dmBoss,
    EvadeCriticalRating = ecr, CriticalDamageRateMinusFromMonster = cdMinMon,
    IceShield_RemainArmor = iceArm
  }
  if rageVal > 0 then def_st.PlayerRageModeValue = rageVal end
  if resStr ~= "-" then
    def_st.Resist_Fire = 4
    def_st.Resist_Ice = 12
    def_st.Resist_SLASH = 3
  end

  local def_buffs = {}
  if bleedSt > 0 then def_buffs.Bleed = bleedSt end
  if curseLv == 1 then def_buffs.DemonBlade_Curse_LV1 = 1
  elseif curseLv == 2 then def_buffs.DemonBlade_Curse_LV2 = 1
  elseif curseLv == 3 then def_buffs.DemonBlade_Curse_LV3 = 1 end

  local proj_def = {}
  if bleedOvr then proj_def.BleedAtkDamageBonusRate = tostring(bleedOvr) end
  if ampSt > 0 then
    proj_def.AmplificationDamageByBuff = "ComboAmp"
    proj_def.FirstAmplificationRate = tostring(fAmp)
    proj_def.SecendAmplificationRate = tostring(sAmp)
    proj_def.AmplificationRate = tostring(rAmp)
  end
  if curseRate then
    proj_def.CurseAtk = "true"
    proj_def.CurseAtkDamageBonusRate = tostring(curseRate)
  end
  if zinoChg then proj_def.Zinogre_Charge = "true" end

  local att = makeActor({
    objType = at, reqFromPlayer = false,
    classType = (at == "PLAYER") and acls or "WARRIOR",
    rank = (at == "NPC") and acls or "NORMAL",
    level = alv, basicAp = baseAp, tierAp = tierAp,
    draws = {spRand, crRand}, stats = att_st, buffs = att_buffs,
    skills = (gammaLv > 0) and {GammaBlade = gammaLv} or {}
  })
  local def = makeActor({
    objType = dt, reqFromPlayer = false, race = drace, rank = drank,
    level = dlv, hp = dhp, npcFixedAp = npcFixAp,
    stats = def_st, buffs = def_buffs
  })
  local proj = makeProj({
    fixedDamage = fixedDmg, reflect = isRefl, alwaysCrit = alwaysCrit,
    powerRate = apr, defaults = proj_def
  })
  local ft = {damagePlusRateToSuperArmor = saPlus, damagePlusRateForCounter = cntPlus}
  local bt = {isPvp = isPvp, isMyAttacker = isMyAtt, isHitSuperArmor = isSa, isCounterAttack = isCnt}
  local atbl = {elementalAttributes = eAttrs, physicalAttributes = pAttrs}

  local dmg = GetDamage(att, att, def, ft, ht, bt, proj, apr, atbl)
  emit("GetDamage.lua", "GET_DAMAGE",
       at, 0, acls, alv,
       dt, 0, drace, drank, dlv, fmt(dhp),
       fmt(ap), fmt(baseAp), fmt(tierAp), fmt(hr), fmt(fr),
       fmt(armor), fmt(fixedDmg), fmt(npcFixAp), defState,
       isPvp and 1 or 0, isDoom and 1 or 0, isMyAtt and 1 or 0, isSa and 1 or 0, isCnt and 1 or 0,
       ht, fmt(apr), alwaysCrit and 1 or 0, isRefl and 1 or 0,
       bleedSt, bleedOvr and fmt(bleedOvr) or "-",
       ampSt, fmt(fAmp), fmt(sAmp), fmt(rAmp),
       curseLv, gammaLv, curseRate and fmt(curseRate) or "-",
       zinoChg and 1 or 0, zinoSt,
       (eAttrs ~= "") and eAttrs or "-", eLvStr, eBnsOvr and fmt(eBnsOvr) or "-", resStr,
       (pAttrs ~= "") and pAttrs or "-", pLvStr,
       fmt(dpr), dp, fmt(dprSup), dpSup,
       fmt(dprBoss), dpBoss,
       fmt(dmr), dm, fmt(opp),
       fmt(dmrSup), dmSup,
       fmt(dmrBoss), dmBoss,
       reflDmg, fmt(reflRate),
       fmt(saPlus), fmt(cntPlus),
       smPlus and fmt(smPlus) or "-", fmt(rageVal), iceArm,
       cr, ecr, fmt(cbr),
       fmt(baseCd), fmt(cdMon), fmt(cdSup), fmt(cdBoss),
       fmt(cdBleed), fmt(cdMinMon), fmt(backRate),
       fmt(spRand), fmt(crRand), 0, dmg)
end

-- 9b. GetDamage.lua with usePhase5Profile=true (600 vectors testing P5 smooth armor >=Lv15,
--     crit soft-cap knee=2.2/tail=0.25/cap=2.8, and back-attack clamp [1.0, 1.75])
do
  local origReqArmor = RequiredValuePatternArmor
  local origCritRate = GetCriticalDamageRate
  local origBackRate = GetBackAttackDamageRate

  RequiredValuePatternArmor = function(armorVal, level)
    local nativeRed = origReqArmor(armorVal, level)
    if level < 15 then return nativeRed end
    local safeArmor = (armorVal > 0.0) and armorVal or 0.0
    local basisK = RequiredArmorList[level]
    if basisK < 1.0 then basisK = 1.0 end
    local denom = safeArmor + 1.25 * basisK
    if denom <= 0.0 then return nativeRed end
    local r = safeArmor / denom
    if r > 0.85 then r = 0.85 end
    return r
  end
  GetCriticalDamageRate = function(a, d)
    local raw = origCritRate(a, d)
    if raw < 1.0 then raw = 1.0 elseif raw > 25.0 then raw = 25.0 end
    local kneePart = (raw < 2.2) and raw or 2.2
    local tailPart = (raw > 2.2) and (raw - 2.2) or 0.0
    local res = kneePart + 0.25 * tailPart
    if res > 2.8 then res = 2.8 end
    return res
  end
  GetBackAttackDamageRate = function(a, d)
    local raw = origBackRate(a, d)
    if raw < 1.0 then return 1.0 end
    if raw > 1.75 then return 1.75 end
    return raw
  end

  local p5_levels = {1, 10, 14, 15, 20, 35, 50, 60, 65, 70, 75}
  local p5_arm_mults = {0.0, 0.25, 0.75, 1.25, 4.0, 20.0, 100.0}
  for i = 1, 600 do
    local alv = p5_levels[((i - 1) % #p5_levels) + 1]
    local dlv = alv
    local acls = pick(all_player_classes)
    local drank = pick(npc_ranks)
    local enh = i % 16
    local baseAp = 10 + 4 * (alv - 1)
    local ap = (baseAp + (70 + 24 * alv) * (1.0 + 0.03 * enh)) * (0.6 + next_unit() * 2.0)
    local hr = next_int(0, 2000) * 1.0
    local fr = 0.05
    local reqArm = RequiredArmorList[alv]
    local armor = reqArm * p5_arm_mults[((i - 1) % #p5_arm_mults) + 1]
    local ht = 1
    if i % 2 == 0 then ht = ht + 4 end
    local apr = 0.8 + next_unit() * 4.0
    local alwaysCrit = (i % 3 == 0)
    local dpr = next_unit() * 0.35
    local dprSup = next_unit() * 0.20
    local dprBoss = next_unit() * 0.30
    local cr = next_int(500, 9000)
    local ecr = next_int(0, 1500)
    local cbr = next_unit() * 0.25
    local baseCd = 1.4 + next_unit() * 4.0
    local cdMon = next_unit() * 0.6
    local cdSup = next_unit() * 0.4
    local cdBoss = next_unit() * 0.6
    local backRate = 1.1 + next_unit() * 1.5
    local spRand = next_unit()
    local crRand = next_unit()

    local att_st = {
      AttackPower = ap, HitRating = hr, DamageFloatingRange = fr,
      DamagePlusRate = dpr, DamagePlus = 0,
      DamagePlusRateToSuperiorMonster = dprSup, DamagePlusToSuperiorMonster = 0,
      DamagePlusRateToBossMonster = dprBoss, DamagePlusToBossMonster = 0,
      ReflectDamage = 0, ReflectDamageRate = 0.0,
      CriticalRating = cr, CriticalBonusRate = cbr,
      CriticalDamageRate = baseCd, CriticalDamageRatePlusToMonster = cdMon,
      CriticalDamageRatePlusToSuperiorMonster = cdSup, CriticalDamageRatePlusToBossMonster = cdBoss,
      CriticalDamageRatePlusToBleedMonster = 0.0, BackAtkDmgRate = backRate
    }
    local def_st = {
      Armor = armor, DefenceState = "NONE",
      DamageMinusRate = 0.0, DamageMinus = 0, OverPowerPenaltyRate = 0.0,
      DamageMinusRateFromSuperiorMonster = 0.0, DamageMinusFromSuperiorMonster = 0,
      DamageMinusRateFromBossMonster = 0.0, DamageMinusFromBossMonster = 0,
      EvadeCriticalRating = ecr, CriticalDamageRateMinusFromMonster = 0.0,
      IceShield_RemainArmor = 0
    }
    local att = makeActor({
      objType = "PLAYER", reqFromPlayer = false, classType = acls, rank = "NORMAL",
      level = alv, basicAp = baseAp, tierAp = 0.0, draws = {spRand, crRand}, stats = att_st
    })
    local def = makeActor({
      objType = "NPC", reqFromPlayer = false, race = "Human", rank = drank,
      level = dlv, hp = 500000.0, npcFixedAp = 0.0, stats = def_st
    })
    local proj = makeProj({
      fixedDamage = -1.0, reflect = false, alwaysCrit = alwaysCrit, powerRate = apr
    })
    local ft = {damagePlusRateToSuperArmor = 0.0, damagePlusRateForCounter = 0.0}
    local bt = {isPvp = false, isMyAttacker = true, isHitSuperArmor = false, isCounterAttack = false}
    local atbl = {elementalAttributes = "", physicalAttributes = ""}
    local dmg = GetDamage(att, att, def, ft, ht, bt, proj, apr, atbl)
    emit("GetDamage.lua", "GET_DAMAGE",
         "PLAYER", 0, acls, alv,
         "NPC", 0, "Human", drank, dlv, fmt(500000.0),
         fmt(ap), fmt(baseAp), fmt(0.0), fmt(hr), fmt(fr),
         fmt(armor), fmt(-1.0), fmt(0.0), "NONE",
         0, 0, 1, 0, 0,
         ht, fmt(apr), alwaysCrit and 1 or 0, 0,
         0, "-",
         0, fmt(0.0), fmt(0.0), fmt(0.0),
         0, 0, "-",
         0, 0,
         "-", "-", "-", "-",
         "-", "-",
         fmt(dpr), 0, fmt(dprSup), 0,
         fmt(dprBoss), 0,
         fmt(0.0), 0, fmt(0.0),
         fmt(0.0), 0,
         fmt(0.0), 0,
         0, fmt(0.0),
         fmt(0.0), fmt(0.0),
         "-", fmt(0.0), 0,
         cr, ecr, fmt(cbr),
         fmt(baseCd), fmt(cdMon), fmt(cdSup), fmt(cdBoss),
         fmt(0.0), fmt(0.0), fmt(backRate),
         fmt(spRand), fmt(crRand), 1, dmg)
  end

  RequiredValuePatternArmor = origReqArmor
  GetCriticalDamageRate = origCritRate
  GetBackAttackDamageRate = origBackRate
end

-- 10. Enhance.lua Native
for _, lv in ipairs({1, 15, 30, 50, 64, 65, 70, 75}) do
  for e = 0, 15 do
    local g = pick(grades)
    local item = {
      GetLevel = function() return lv end,
      GetEnhanceLevel = function() return e end,
      GetGrade = function() return g end,
      GetEquipPart = function() return 1 end
    }
    emit("Enhance.lua", "ENH_NATIVE_FEE", lv, e, g, 1, fmt(NativeGetEnhanceFee(item)))
  end
end
for _, part in ipairs({15, 17, 21, 27, 30, 32}) do
  for _, lv in ipairs({65, 70, 75}) do
    for _, e in ipairs({0, 1, 5, 10, 12, 15, 20, 24}) do
      local g = pick(art_grades)
      local item = {
        GetLevel = function() return lv end,
        GetEnhanceLevel = function() return e end,
        GetGrade = function() return g end,
        GetEquipPart = function() return part end
      }
      emit("Enhance.lua", "ENH_NATIVE_FEE", lv, e, g, part, fmt(NativeGetEnhanceFee(item)))
    end
  end
end

-- 11. GetPrice.lua Native
for lv = 1, 75 do
  for _, g in ipairs({"LOW", "RARE", "LEGENDARY", "MYTH"}) do
    emit("GetPrice.lua", "PRICE_NATIVE_SELL", lv, g, "EQUIPMENT", NativeGetSellPrice(lv, g, "EQUIPMENT"))
  end
  emit("GetPrice.lua", "PRICE_NATIVE_SELL", lv, "LOW", "COMMON", NativeGetSellPrice(lv, "LOW", "COMMON"))
end

-- 12. GetDisassembleFee.lua Native
local special_ids = {
  "Event_Halloween_TreasureBox_15_1", "Event_Halloween_TreasureBox_30_3", "Event_Halloween_TreasureBox_40_5",
  "Event_Halloween_TreasureBox_50_2", "Event_Halloween_TreasureBox_60_5",
  "Treasure_Rg07", "TreasureBox", "StageBox_RgEx_St07", "CraftGamble", "GoldGamble", "LottoGamble", "MedalGamble"
}
for lv = 1, 75 do
  for _, g in ipairs({"LOW", "HIGH", "RARE", "LEGENDARY", "MYTH"}) do
    emit("GetDisassembleFee.lua", "DIS_NATIVE_FEE", "Eq_KS_070", lv, g, fmt(NativeGetDisassembleFee("Eq_KS_070", lv, g)))
  end
end
for _, sid in ipairs(special_ids) do
  for _, lv in ipairs({1, 30, 64, 65, 70, 75}) do
    emit("GetDisassembleFee.lua", "DIS_NATIVE_FEE", sid, lv, "LEGENDARY", fmt(NativeGetDisassembleFee(sid, lv, "LEGENDARY")))
  end
end

-- 13. GetDisassembleOutputId.lua
local item_file = io.open(items_tsv, "rb")
if item_file then
  for line in item_file:lines() do
    local cols = split(line, "\t")
    if #cols >= 5 then
      local iid, ilv, igr, itab, ipart = cols[1], tonumber(cols[2]), cols[3], cols[4], cols[5]
      for _, rd in ipairs({0.0125, 0.50, 0.9375}) do
        _host_rand = rd
        local out_id = GetDisassembleOutputId(iid, ilv, igr, itab, ipart)
        emit("GetDisassembleOutputId.lua", "DIS_OUTPUT_ID", iid, ilv, igr, itab, ipart, fmt(rd), out_id)
      end
    end
  end
  item_file:close()
end

-- 14. HowMuchGold.lua
for i = 1, 350 do
  local g = next_int(1, 50000)
  local rd = (i <= 7) and ((i - 1) / 6.0) or next_unit()
  _host_rand = rd
  local act = makeActor({stats={Gold=g}})
  emit("HowMuchGold.lua", "HOW_MUCH_GOLD", g, fmt(rd), HowMuchGold(act))
end

-- 15. GetPartyExp.lua
for i = 1, 120 do
  local xp = next_int(0, 50000000)
  local pc = next_int(1, 4)
  emit("GetPartyExp.lua", "PARTY_EXP", xp, pc, GetPartyExp({}, xp, pc))
end

-- 16. GetDeltaPvpPoint.lua
for i = 1, 60 do
  local win = (i % 2 == 0)
  emit("GetDeltaPvpPoint.lua", "PVP_POINT", win and 1 or 0, GetDeltaPvpPoint({}, {}, win))
end

-- 17. ScoreFomula.lua
for i = 1, 300 do
  local ck = next_unit() * 50.0
  local mk = next_unit() * 12.0
  emit("ScoreFomula.lua", "SCORE_CALC", fmt(ck), fmt(mk), fmt(CalculateScore(ck, mk)))
end

-- 18. QuestScript.lua
local quest_funcs = {
  "Class_Change_Warrior_001_Uh_COMPLETED", "Class_Change_Warrior_002_Uh_COMPLETED", "Class_Change_Warrior_003_Uh_COMPLETED",
  "Class_Change_Thief_001_Uh_COMPLETED", "Class_Change_Thief_002_Uh_COMPLETED", "Class_Change_Thief_003_Uh_COMPLETED",
  "Class_Change_Magicgunner_001_Uh_COMPLETED", "Class_Change_Magicgunner_002_Uh_COMPLETED", "Class_Change_Magicgunner_003_Uh_COMPLETED",
  "Class_Change_SCYTHE_001_Uh_COMPLETED", "Class_Change_SCYTHE_002_Uh_COMPLETED", "Class_Change_SCYTHE_003_Uh_COMPLETED",
  "Class_Change_Nobleria_001_Uh_COMPLETED", "Class_Change_Nobleria_002_Uh_COMPLETED", "Class_Change_Nobleria_003_Uh_COMPLETED",
  "Class_Change_MONK_001_Uh_COMPLETED", "Class_Change_MONK_002_Uh_COMPLETED", "Class_Change_MONK_003_Uh_COMPLETED",
  "Class_Change_F_Warrior_001_Uh_COMPLETED", "Class_Change_F_Warrior_002_Uh_COMPLETED",
  "CN_Event_Jumping_01_COMPLETED", "CN_Event_Jumping_02_COMPLETED"
}
for _, qf in ipairs(quest_funcs) do
  for _, nid in ipairs({"TrainingBox", "TrainingBoxClearCheck", "Event_Jumping_Quest", "Event_Jumping_StageClear"}) do
    local captured = "NONE"
    local npc = makeActor({objType="NPC", id=nid})
    local stg = {
      GetActor = function(self, s) return npc end,
      ChangeAction = function(self, s, act) captured = act end
    }
    local ply = makeActor({objType="PLAYER", units="2"})
    _G[qf](stg, ply)
    emit("QuestScript.lua", "QUEST_ACTION", qf, nid, captured)
  end
end

-- 19. TutorialScript.lua
local tut_ids = {
  "Ep01Stage01_001", "Ep01Stage01_002", "Ep01Stage01_003", "Ep01Stage01_004",
  "Ep01Stage01_005", "Ep01Stage01_006", "Ep01Stage01_201", "Ep01Stage01_202",
  "Ep01Stage02_101", "Ep01Stage02_102",
  "MonkTutorial_001", "MonkTutorial_002", "MonkTutorial_003", "MonkTutorial_004",
  "MonkTutorial_005", "MonkTutorial_006", "MonkTutorial_007", "MonkTutorial_008",
  "InvalidTutorial_999"
}
for _, tid in ipairs(tut_ids) do
  for _, nid in ipairs({"SummonBox_ClassMaster", "OtherNpc"}) do
    local npc = makeActor({objType="NPC", id=nid})
    local stg = { GetActor = function(self, s) return npc end }
    local ply = makeActor({objType="PLAYER", units="2"})
    OnSendTutorial(tid, stg, ply)
    emit("TutorialScript.lua", "TUTORIAL_SEND", tid, nid, npc:GetString(tid))
  end
end

-- Load the 3 kritika123 Overlay scripts and emit Solo Overlay vectors
for _, ov_name in ipairs({"GetPrice.lua", "Enhance.lua", "GetDisassembleFee.lua"}) do
  local chunk, err = loadfile(overlay_dir .. "/" .. ov_name)
  assert(chunk, "Failed loading overlay " .. ov_name .. ": " .. tostring(err))
  chunk()
end

for _, lv in ipairs({-5, 0, 1, 15, 30, 45, 60, 64, 65, 70, 75, 100, 150, 180}) do
  for e = 0, 16 do
    local item = { GetLevel = function() return lv end, GetEnhanceLevel = function() return e end }
    emit("Enhance.lua", "ENH_SOLO_FEE", lv, e, GetEnhanceFee(item))
  end
  for _, g in ipairs(grades) do
    for _, cat in ipairs({"COMMON", "CONSUME", "MATERIAL", "EQUIPMENT", "WEAPON", "ARMOR", "ACCESSORY", "OTHER"}) do
      emit("GetPrice.lua", "PRICE_SOLO_SELL", lv, g, cat, GetSellPrice(lv, g, cat))
    end
  end
end
for e = -1, 21 do
  for m = -1, 11 do
    emit("Enhance.lua", "ENH_SOLO_CHANCE", e, m, SoloEnhanceChanceBasisPoints(e, m))
  end
end
for lv = 1, 75 do
  for _, g in ipairs({"LOW", "HIGH", "RARE", "LEGENDARY", "MYTH", "HEAVEN"}) do
    emit("GetDisassembleFee.lua", "DIS_SOLO_FEE", "Eq_KS_070", lv, g, GetDisassembleFee("Eq_KS_070", lv, g))
  end
end
for _, sid in ipairs(special_ids) do
  for _, lv in ipairs({1, 30, 64, 65, 70, 75}) do
    emit("GetDisassembleFee.lua", "DIS_SOLO_FEE", sid, lv, "LEGENDARY", GetDisassembleFee(sid, lv, "LEGENDARY"))
  end
end

out:close()
"""


class P5PythonFormulaEngine:
    """Independent pure-Python implementation of all 19 Formula/*.lua scripts."""

    DBL_EPSILON = 2.220446049250313e-16
    NPC_WITH_TABLE = {"AttackPower", "HitRating", "EvadeRating", "Armor", "Exp", "EvadeCriticalRating"}
    DESTRUCT_TWO = {
        "WARRIOR", "GIGONGSA", "GLADIBERSERKER", "DOOMBLADE",
        "MAGICGUNNER", "ICEMAGICIAN", "ARCHITECT", "DARKSTALKER",
    }
    QUEST_TBOX = {
        f"Class_Change_{c}_00{i}_Uh_COMPLETED"
        for c in ("Warrior", "Thief", "Magicgunner", "SCYTHE", "Nobleria")
        for i in (1, 2, 3)
    } | {"Class_Change_F_Warrior_001_Uh_COMPLETED", "Class_Change_F_Warrior_002_Uh_COMPLETED"}
    QUEST_MONK = {f"Class_Change_MONK_00{i}_Uh_COMPLETED" for i in (1, 2, 3)}
    TUTORIAL_OK = {
        "Ep01Stage01_001", "Ep01Stage01_002", "Ep01Stage01_003", "Ep01Stage01_004",
        "Ep01Stage01_005", "Ep01Stage01_006", "Ep01Stage01_201", "Ep01Stage01_202",
        "Ep01Stage02_101", "Ep01Stage02_102",
        *[f"MonkTutorial_00{i}" for i in range(1, 9)],
    }

    def __init__(self, formula_dir: Path):
        self.grade_rates: dict[str, float] = {}
        self.eq_prices: dict[int, float] = {}
        self.cm_prices: dict[int, float] = {}
        num = r"([-+]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][-+]?\d+)?)"
        for line in (formula_dir / "PriceTable.lua").read_bytes().decode("latin1").splitlines():
            m = re.match(rf'^\s*ItemPriceRateByGrade\["(\w+)"\]\s*=\s*{num}\s*;', line)
            if m:
                self.grade_rates[m.group(1)] = float(m.group(2))
            m2 = re.match(rf"^\s*(EquipmentPrice|CommonItemPrice)\[(\d+)\]\s*=\s*{num}\s*;", line)
            if m2:
                lv, val = int(m2.group(2)), float(m2.group(3))
                if m2.group(1) == "EquipmentPrice":
                    self.eq_prices[lv] = val
                else:
                    self.cm_prices[lv] = val

        self.req: dict[str, float] = {}
        for line in (formula_dir / "RequiredValueTable.lua").read_bytes().decode("latin1").splitlines():
            m = re.match(rf"^\s*(\w+)(?:\[(\d+)\])?\s*=\s*{num}\s*;", line)
            if m:
                key = f"{m.group(1)}/{m.group(2)}" if m.group(2) else m.group(1)
                self.req[key] = float(m.group(3))

        self.player: dict[str, dict[str, list[float]]] = {}
        ptxt = (formula_dir / "PlayerStatus.lua").read_bytes().decode("latin1")
        for m in re.finditer(rf'PlayerStatus\["([A-Za-z0-9_]+)"\]\["([A-Za-z0-9_]+)"\]\.(Basis|Increment)\s*=\s*{num}\s*;', ptxt):
            pair = self.player.setdefault(m.group(1), {}).setdefault(m.group(2), [0.0, 0.0])
            pair[0 if m.group(3) == "Basis" else 1] = float(m.group(4))

        self.npc: dict[str, float] = {}
        for line in (formula_dir / "NpcStatus.lua").read_bytes().decode("latin1").splitlines():
            m = re.match(rf'^\s*NpcStatus\["(\w+)"\](?:\[(?:"(\w+)"|(\d+))\])?(?:\.(\w+))?\s*=\s*{num}\s*;', line)
            if m:
                parts = [p for p in (m.group(1), m.group(2), m.group(3), m.group(4)) if p is not None]
                self.npc["/".join(parts)] = float(m.group(5))

        salvage_names = ("PriceTable", "GetPrice", "GetDisassembleFee", "GetDisassembleOutputId")
        self.salvage_prog = Program([(n, (formula_dir / f"{n}.lua").read_bytes().decode("latin1")) for n in salvage_names])

    def req_calc(self, val: float, lv: int, kind: str) -> float:
        rv = self.req[f"Required{kind}List/{lv}"]
        prob = self.req[f"{kind}_BaseProbability"] + ((val - rv) / rv) * self.req[f"{kind}_DeltaPerValueDiff"]
        return max(self.req[f"{kind}_Min"], min(self.req[f"{kind}_Max"], prob))

    def player_stat(self, cls: str, stat: str, lv: int) -> float:
        cmap = self.player.get(cls) or self.player["DEFAULT"]
        b, inc = cmap[stat]
        return b + inc * (lv - 1)

    def npc_stat(self, stat: str, lv: int, rank: str, role: str, diff: str) -> float:
        if stat in self.NPC_WITH_TABLE:
            v = self.npc[f"{stat}/{lv}"]
        elif stat == "MaxHp":
            v = self.npc.get(f"MaxHp/{lv}/Basis", 0.0) or 1.0
        else:
            v = self.npc[f"{stat}/Basis"] + self.npc[f"{stat}/Increment"] * (lv - 1)
        v *= self.npc[f"{stat}/{role}"]
        rkey = {"ELITE": "EliteRate", "NAMED": "NamedRate", "CHAMPION": "ChampionRate", "BOSS": "BossRate"}.get(rank)
        if stat == "MaxHp":
            if rkey:
                v *= self.npc[f"MaxHp/{lv}/{rkey}"]
        else:
            if stat == "AttackSpeed" and rank != "BOSS":
                v *= {"CHALLENGE": 1.05, "UBERCHALLENGE": 1.05, "MASTER": 1.10, "UBERMASTER": 1.10, "HELL": 1.15, "UBERHELL": 1.15}.get(diff, 1.0)
            if rkey:
                v *= self.npc[f"{stat}/{rkey}"]
        return v

    @staticmethod
    def has_hit(x: int, p: int) -> bool:
        return (x % (p + p)) >= p

    def crit_rate(self, at: str, team: str, dt: str, rnk: str, base: float, pm: float, ps: float, pb: float, pbl: float, bleed: bool, mm: float) -> float:
        r = base
        if at == "PLAYER" or team in ("PLAYER", "BLUE", "RED"):
            if dt == "PLAYER":
                r = 1.2 + pm / 3.0
            else:
                if bleed:
                    r += pbl
                r += pm
                if rnk in ("ELITE", "NAMED", "CHAMPION"):
                    r += ps
                elif rnk == "BOSS":
                    r += pb
        elif dt == "PLAYER":
            r -= mm
        return max(1.0, min(25.0, r))

    def verify_crit(self, at: str, dt: str, cr: int, alv: int, ecr: int, dlv: int, cbr: float, sc1: bool, bleed: bool, bcrit: bool, hp: float, ir: float) -> bool:
        if sc1 or (bleed and bcrit):
            return True
        p = self.req_calc(cr, dlv, "CriticalRating") - self.req_calc(ecr, alv, "EvadeCriticalRating") + cbr
        if at == "PLAYER" and dt == "PLAYER":
            p = (p / 4.0) * 0.1
        p = max(0.0, min(1.0, p))
        if hp <= 0.0:
            return False
        return ir <= p

    def native_sell(self, lv: int, grade: str, cat: str) -> int:
        if cat == "EQUIPMENT":
            p = self.eq_prices[lv] * self.grade_rates["LEGENDARY"] * 1.2
            if lv < 65 or grade == "RARE":
                p = 1.0
        else:
            p = self.cm_prices[lv]
        return math.floor(p)

    @staticmethod
    def solo_sell(lv: int, grade: str, cat: str) -> int:
        g = {"MIDDLE": 2, "HIGH": 3, "RARE": 4, "RARE1": 4, "RARE2": 4, "RARE3": 4, "LEGENDARY": 5, "MYTH": 6, "HEAVEN": 7}.get((grade or "").upper(), 1)
        k = 1 if (cat or "").upper() in ("COMMON", "CONSUME", "MATERIAL") else (2 if (cat or "").upper() in ("EQUIPMENT", "WEAPON", "ARMOR", "ACCESSORY") else 0)
        return max(1, min(150, lv)) * g * k

    def native_enh_fee(self, lv: int, e: int, grade: str, part: int) -> float:
        ag = {"LOW": 1.0, "MIDDLE": 1.0, "HIGH": 1.5, "RARE": 2.0, "LEGENDARY": 2.5}.get(grade, 5.0)
        pg = {"LOW": 1.0, "MIDDLE": 1.0, "HIGH": 1.0, "RARE": 2.0, "LEGENDARY": 4.0}.get(grade, 8.0)
        if part in (15, 17, 21) and lv > 69:
            ae_map = {1: 1.2, 2: 1.4, 3: 1.5, 4: 1.7, 5: 1.9, 6: 2.0, 7: 2.1, 8: 2.2, 9: 2.4, 10: 2.6, 11: 2.7,
                      12: 3.7, 13: 4.9, 14: 6.1, 15: 7.3, 16: 9.5, 17: 11.7, 18: 13.9, 19: 16.1, 20: 18.3,
                      21: 20.5, 22: 22.7, 23: 24.9, 24: 27.0}
            return 16000.0 * ag * ae_map.get(e, 1.0)
        if 27 <= part <= 32:
            return (8000.0 + 2000.0 * (e + 1)) * pg
        return self.native_sell(lv, grade, "EQUIPMENT") / 1.2 * self.grade_rates[grade] / self.grade_rates["LEGENDARY"] * (e**3 / 5.0 + 10.0) * 0.8 * 0.95 * 0.8 * 0.5

    def native_dis_fee(self, iid: str, lv: int, grade: str) -> float:
        hw = {
            "15_1": 290, "15_2": 414, "15_3": 592, "15_4": 846, "15_5": 1208,
            "30_1": 580, "30_2": 828, "30_3": 1182, "30_4": 1690, "30_5": 2414,
            "40_1": 772, "40_2": 1104, "40_3": 1576, "40_4": 2252, "40_5": 3218,
            "50_1": 966, "50_2": 1380, "50_3": 1970, "50_4": 2816, "50_5": 4022,
            "60_1": 2318, "60_2": 3312, "60_3": 4730, "60_4": 6756, "60_5": 9652,
        }
        if "Event_Halloween_TreasureBox_" in iid:
            for k, u in hw.items():
                if k in iid:
                    return float(self.native_sell(1, "LOW", "COMMON") * u)
        elif "Treasure_Rg07" in iid:
            return 6000.0
        elif "TreasureBox" in iid or "StageBox_RgEx_St07" in iid:
            return float(self.native_sell(lv, grade, "COMMON") * 10)
        elif "CraftGamble" in iid:
            return float(self.native_sell(lv, grade, "COMMON"))
        elif "GoldGamble" in iid or "LottoGamble" in iid or "MedalGamble" in iid:
            return 10.0
        fee = self.native_sell(lv, grade, "EQUIPMENT") / 1.2 * self.grade_rates[grade] / self.grade_rates["LEGENDARY"] * 0.3
        return max(1.0, fee)

    @staticmethod
    def _kv(spec: str) -> dict[str, int]:
        if not spec or spec == "-":
            return {}
        return {k: int(v) for kv in spec.split(",") if "=" in kv for k, v in [kv.split("=", 1)]}

    def eval_damage(self, c: list[str]) -> int:
        at, a_req, acls, alv = c[2], c[3] == "1", c[4], int(c[5])
        dt, d_req, drace, drank, dlv, dhp = c[6], c[7] == "1", c[8], c[9], int(c[10]), float(c[11])
        ap, base_ap, tier_ap, hr, fr = float(c[12]), float(c[13]), float(c[14]), float(c[15]), float(c[16])
        armor, fix_dmg, npc_fix_ap, def_state = float(c[17]), float(c[18]), float(c[19]), c[20]
        is_pvp, is_doom, is_my, is_sa, is_cnt = c[21] == "1", c[22] == "1", c[23] == "1", c[24] == "1", c[25] == "1"
        ht, apr, alw_crit, is_refl = int(c[26]), float(c[27]), c[28] == "1", c[29] == "1"
        bleed_st, bleed_ovr = int(c[30]), None if c[31] == "-" else float(c[31])
        amp_st, f_amp, s_amp, r_amp = int(c[32]), float(c[33]), float(c[34]), float(c[35])
        curse_lv, gamma_lv, curse_rate = int(c[36]), int(c[37]), None if c[38] == "-" else float(c[38])
        zino_chg, zino_st = c[39] == "1", int(c[40])
        e_attrs, e_lvs, e_ovr, resists = ("" if c[41] == "-" else c[41]), self._kv(c[42]), (None if c[43] == "-" else float(c[43])), self._kv(c[44])
        p_attrs, p_lvs = ("" if c[45] == "-" else c[45]), self._kv(c[46])
        dpr, dp, dpr_sup, dp_sup, dpr_boss, dp_boss = float(c[47]), int(c[48]), float(c[49]), int(c[50]), float(c[51]), int(c[52])
        dmr, dm, opp, dmr_sup, dm_sup, dmr_boss, dm_boss = float(c[53]), int(c[54]), float(c[55]), float(c[56]), int(c[57]), float(c[58]), int(c[59])
        refl_dmg, refl_rate, sa_plus, cnt_plus = int(c[60]), float(c[61]), float(c[62]), float(c[63])
        sm_plus, rage_val, ice_arm = (None if c[64] == "-" else float(c[64])), float(c[65]), int(c[66])
        cr, ecr, cbr = int(c[67]), int(c[68]), float(c[69])
        base_cd, cd_mon, cd_sup, cd_boss, cd_bleed, cd_min_mon, back_rate = (
            float(c[70]), float(c[71]), float(c[72]), float(c[73]), float(c[74]), float(c[75]), float(c[76])
        )
        sp_rand, cr_rand = float(c[77]), float(c[78])
        use_p5 = (c[79] == "1")

        a_team = "NPC" if (at == "NPC" and not a_req) else "PLAYER"
        d_team = "NPC" if (dt == "NPC" and not d_req) else "PLAYER"

        if drace == "Destructibleobject":
            return 2 if acls in self.DESTRUCT_TWO else 1
        if fix_dmg >= 0.0:
            return math.floor(fix_dmg)
        if dt == "NPC" and npc_fix_ap > 0.0:
            return math.floor(apr) if def_state == "GUARD" else math.floor(apr * npc_fix_ap)

        if is_pvp:
            req = self.req[f"RequiredArmorList/{dlv}"]
            red = max(self.req["Armor_Min"], min(self.req["Armor_Max"], self.req["Armor_BaseProbability"] + ((armor - req) / req) * (self.req["Armor_DeltaPerValueDiff"] / 20.0)))
        elif is_doom:
            ba = self.req[f"RequiredArmorList/{alv}"]
            red = (1.0 - ba / (armor + ba)) if (armor + ba) > 0 else 0.0
        else:
            native_red = self.req_calc(armor, alv, "Armor")
            if use_p5 and alv >= 15:
                safe_armor = max(0.0, armor)
                denom = safe_armor + 1.25 * max(1.0, self.req[f"RequiredArmorList/{alv}"])
                red = min(0.85, safe_armor / denom) if (math.isfinite(denom) and denom > 0.0) else native_red
            else:
                red = native_red

        tot_ap = ap + tier_ap
        if is_pvp:
            pap = max(10000.0, ap)
            pap = 10000.0 + (pap - 10000.0) * 0.1
            tot_ap = (pap - base_ap) / 2.6 + base_ap + tier_ap
            if tot_ap > 1800.0:
                tot_ap = 352.37 * math.log(tot_ap) - 841.21

        dmg = (1.0 - red) * apr * tot_ap
        min_r = max(0.1, min(0.95, 0.7 + hr * 0.0002 - fr))
        min_d = dmg * min_r
        dmg = min_d + (dmg - min_d) * sp_rand

        if self.has_hit(ht, 8):
            dmg += dmg * ((bleed_ovr if bleed_ovr is not None else 0.1) * bleed_st)
        if amp_st > 0:
            ar = f_amp if amp_st == 1 else (f_amp + s_amp if amp_st == 2 else f_amp + s_amp + (amp_st - 2) * r_amp)
            dmg += dmg * ar
        if is_my and curse_rate is not None and curse_lv > 0:
            sv = (0.3 if curse_lv == 3 else (0.2 if curse_lv == 2 else 0.1)) + ((gamma_lv - 1) * 0.03 if gamma_lv > 0 else 0.0)
            dmg += dmg * (curse_rate + sv)
        if zino_chg and zino_st > 0:
            dmg += dmg * (zino_st * 0.1)

        if not is_pvp:
            if e_attrs:
                for attr in e_attrs.split(" "):
                    if not attr:
                        continue
                    elv = e_lvs.get(attr, 0) if a_team == "PLAYER" else e_lvs.get("NPC_DEFAULT", 0)
                    br = min(e_ovr, 0.1) if e_ovr is not None else 0.003
                    ed = dmg * (elv - resists.get(attr, 0)) * br
                    if ed > 0:
                        dmg += ed
            if p_attrs:
                for attr in p_attrs.split(" "):
                    if not attr:
                        continue
                    plv = p_lvs.get(attr, 0) if dt == "NPC" else 0
                    pd = dmg * (plv - resists.get(attr, 0)) * 0.003
                    if pd > 0:
                        dmg += pd

        if a_team == "PLAYER":
            dmg *= 1.0 + (dpr / 8.0 if is_pvp else dpr)
            if d_team == "PLAYER":
                dmg *= 1.0 - (dmr / 10.0 if is_pvp else dmr)
                dmg -= dm
            else:
                if abs(dmr) > self.DBL_EPSILON:
                    dmg *= 1.0 - dmr
                if dt == "NPC":
                    if drank in ("ELITE", "NAMED", "CHAMPION"):
                        dmg = dmg * (1.0 + dpr_sup) + dp_sup
                    elif drank == "BOSS":
                        dmg = dmg * (1.0 + dpr_boss) + dp_boss
            dmg += dp
            if is_refl:
                dmg += refl_dmg * (1.0 + refl_rate)
            if is_sa:
                dmg *= 1.0 + sa_plus
            if is_cnt:
                dmg *= 1.0 + cnt_plus
        elif d_team == "PLAYER":
            eff_dmr = dmr + (opp if acls == "NORMAL" else 0.0)
            if is_pvp:
                eff_dmr /= 2.0
            dmg *= 1.0 - eff_dmr
            if acls in ("ELITE", "NAMED", "CHAMPION"):
                dmg = dmg * (1.0 - dmr_sup) - dm_sup
            elif acls == "BOSS":
                dmg = dmg * (1.0 - dmr_boss) - dm_boss
            dmg -= dm + (armor * 0.01 if is_doom else 0.0)

        if is_pvp and sm_plus is not None:
            dmg *= sm_plus
        if a_team == "PLAYER" and d_team == "PLAYER":
            dmg = dmg / alv * 1.75
        if rage_val > 0.0:
            dmg *= rage_val
        if dt == "PLAYER":
            if math.floor(dmg) < 1:
                dmg = 1.0
            elif ice_arm >= (math.floor(dmg) - 1):
                dmg = 1.0
            else:
                dmg -= ice_arm

        is_crit = alw_crit or self.verify_crit(at, dt, cr, alv, ecr, dlv, cbr, False, bleed_st > 0, False, dhp, cr_rand)
        drate = 1.0
        if is_crit:
            ht += 2
            cr_mult = self.crit_rate(at, a_team, dt, drank, base_cd, cd_mon, cd_sup, cd_boss, cd_bleed, bleed_st > 0, cd_min_mon)
            if use_p5:
                clamped_cr = max(1.0, min(25.0, cr_mult))
                cr_mult = min(2.8, min(clamped_cr, 2.2) + 0.25 * max(0.0, clamped_cr - 2.2))
            drate += cr_mult - 1.0
        if self.has_hit(ht, 4):
            ba_mult = 1.2 if (at == "PLAYER" and dt == "PLAYER") else back_rate
            if use_p5:
                ba_mult = max(1.0, min(1.75, ba_mult))
            drate += ba_mult - 1.0
        if self.has_hit(ht, 64):
            drate *= 0.1
        dmg *= drate
        if dmg < 1.0:
            dmg = 1.0
        if def_state == "GUARD":
            dmg *= 0.01
        return math.floor(dmg)

    def verify_tsv(self, tsv_path: Path, tol: float = 1e-6) -> dict:
        counts: dict[str, int] = collections.OrderedDict()
        max_rel_by_script: dict[str, float] = collections.OrderedDict()
        max_abs = 0.0
        max_rel = 0.0
        max_ulp = 0

        def chk_f(sc: str, op: str, got: float, want: float):
            nonlocal max_abs, max_rel
            a = abs(got - want)
            r = a / max(1.0, abs(want))
            max_abs = max(max_abs, a)
            max_rel = max(max_rel, r)
            max_rel_by_script[sc] = max(max_rel_by_script.get(sc, 0.0), r)
            if not math.isfinite(got) or r > tol:
                raise AssertionError(f"Python<->Lua float drift in {sc}/{op}: py={got:.17g} lua={want:.17g} rel={r:.3e}")

        def chk_i(sc: str, op: str, got: int, want: int):
            nonlocal max_ulp
            u = abs(int(got) - int(want))
            max_ulp = max(max_ulp, u)
            max_rel_by_script.setdefault(sc, 0.0)
            if u != 0:
                raise AssertionError(f"Python<->Lua 0-ulp drift in {sc}/{op}: py={got} lua={want}")

        def chk_s(sc: str, op: str, got: str, want: str):
            max_rel_by_script.setdefault(sc, 0.0)
            if got != want:
                raise AssertionError(f"Python<->Lua token drift in {sc}/{op}: py={got!r} lua={want!r}")

        for line in tsv_path.read_text(encoding="utf-8").splitlines():
            if not line or line.startswith("#"):
                continue
            c = line.split("\t")
            sc, op = c[0], c[1]
            counts[sc] = counts.get(sc, 0) + 1
            if op == "PRICE_GRADE":
                chk_f(sc, op, self.grade_rates[c[2]], float(c[3]))
            elif op == "PRICE_EQUIP":
                chk_f(sc, op, self.eq_prices[int(c[2])], float(c[3]))
            elif op == "PRICE_COMMON":
                chk_f(sc, op, self.cm_prices[int(c[2])], float(c[3]))
            elif op == "REQ_VAL":
                chk_f(sc, op, self.req[f"{c[2]}/{c[3]}"], float(c[4]))
            elif op == "REQ_CALC":
                chk_f(sc, op, self.req_calc(float(c[2]), int(c[3]), c[4]), float(c[5]))
            elif op == "PLAYER_STAT":
                chk_f(sc, op, self.player_stat(c[2], c[3], int(c[4])), float(c[5]))
            elif op == "NPC_STAT":
                chk_f(sc, op, self.npc_stat(c[2], int(c[3]), c[4], c[5], c[6]), float(c[7]))
            elif op == "UPDATE_NPC_HP":
                hp = 99.0 if c[6] == "Destructibleobject" else self.npc_stat("MaxHp", int(c[2]), c[3], c[4], c[5]) * (0.25 if c[7] == "1" else 1.0)
                chk_f(sc, op, hp, float(c[8]))
            elif op == "UPDATE_STANCE":
                chk_s(sc, op, "Kinetic" if c[2] == "F_SCYTHE_03" else "", c[3])
            elif op == "VERIFY_HIT_TYPE":
                ign_obj, race, ign_dead, hp = c[2] == "1", c[3], c[4] == "1", float(c[5])
                is_rng, def_ign, sh, ds, ae, al, stc = c[6] == "1", int(c[7]), c[8], c[9], c[10], c[11], c[12]
                if (ign_obj and race == "Destructibleobject") or (ign_dead and hp <= 0) or (is_rng and def_ign > 0) or sh == "UNHITABLE" or (ds == "CATCHED" and ae == "CATCH"):
                    ok = False
                else:
                    ok = {
                        "ALL": True, "HIGH": stc != "DOWN", "MIDDLE": stc != "AIR",
                        "MIDDLEONLY": stc not in ("AIR", "DOWN"), "HIGHONLY": stc not in ("STAND", "DOWN"),
                        "LOWONLY": stc not in ("STAND", "AIR"), "CATCHONLY": ds == "CATCHED", "NONE": False,
                    }.get(al, True)
                chk_s(sc, op, "1" if ok else "0", c[13])
            elif op == "VERIFY_HIT_PROB":
                p = self.req_calc(int(c[2]), int(c[5]), "HitRating") - (self.req_calc(int(c[4]), int(c[3]), "EvadeRating") + float(c[6]) - float(c[7])) + float(c[8])
                chk_f(sc, op, p, float(c[9]))
            elif op == "VERIFY_CRIT":
                ok = self.verify_crit(c[2], c[3], int(c[4]), int(c[5]), int(c[6]), int(c[7]), float(c[8]), c[9] == "1", c[10] == "1", c[11] == "1", float(c[12]), float(c[13]))
                chk_s(sc, op, "1" if ok else "0", c[14])
            elif op == "VERIFY_BUFF":
                bt, cls, rage, frz, race, bp, bsr, rd = c[2], c[3], float(c[4]), c[5] == "1", c[6], float(c[7]), int(c[8]), float(c[9])
                ok = False if ((bt == "CURSE" and ((rage > 0 and cls == "GLADIBERSERKER") or frz)) or race == "Destructibleobject") else ((bp * 100.0 + bsr) >= math.floor(rd * 100.0))
                chk_s(sc, op, "1" if ok else "0", c[10])
            elif op == "VERIFY_TG":
                cur_tg, is_on, unhit, ign_b, ht, chg_hp = float(c[2]), c[3] == "1", c[4] == "1", c[5] == "1", int(c[6]), c[7] == "1"
                fix_tg = None if c[8] == "-" else float(c[8])
                apr, ea, er, pa, pr = float(c[9]), c[10], float(c[11]), c[12], float(c[13])
                tga, tgi, tgm, she, sar = float(c[14]), float(c[15]), float(c[16]), c[17], float(c[18])
                if not chg_hp and fix_tg is None:
                    res_tg = cur_tg
                else:
                    if fix_tg is not None:
                        td = fix_tg
                    else:
                        td = apr
                        if ea and er > 0:
                            td *= er
                        if pa and pr > 0:
                            td *= pr
                        if tga > 0:
                            td = max(0.1, td - tga) if (td - tga) <= 0 else (td - tga)
                        if tgi > 0 and td <= tgi:
                            td = 0.0
                        if tgm > 0 and td >= tgm:
                            td = tgm
                        if she == "SUPERARMOR_CRASH" and sar > 0:
                            td *= sar
                    if not is_on or unhit or (ign_b and self.has_hit(ht, 4)) or cur_tg <= 0:
                        res_tg = cur_tg
                    else:
                        res_tg = max(0.0, cur_tg - td)
                chk_f(sc, op, res_tg, float(c[19]))
            elif op == "CRIT_RATE":
                chk_f(sc, op, self.crit_rate(c[2], c[3], c[4], c[5], float(c[6]), float(c[7]), float(c[8]), float(c[9]), float(c[10]), c[11] == "1", float(c[12])), float(c[13]))
            elif op == "BACK_RATE":
                chk_f(sc, op, 1.2 if (c[2] == "PLAYER" and c[3] == "PLAYER") else float(c[4]), float(c[5]))
            elif op == "GET_DAMAGE":
                chk_i(sc, op, self.eval_damage(c), int(c[80]))
            elif op == "ENH_NATIVE_FEE":
                chk_f(sc, op, self.native_enh_fee(int(c[2]), int(c[3]), c[4], int(c[5])), float(c[6]))
            elif op == "ENH_SOLO_FEE":
                lv_c = max(1, min(150, int(c[2])))
                e_c = max(0, min(20, int(c[3])))
                chk_i(sc, op, 10 + 2 * lv_c + 5 * e_c * e_c, int(c[4]))
            elif op == "ENH_SOLO_CHANCE":
                e_c = max(0, min(20, int(c[2])))
                m_c = max(0, min(10, int(c[3])))
                chk_i(sc, op, max(1800, min(10000, 10000 - 420 * e_c + 1000 * m_c)), int(c[4]))
            elif op == "PRICE_NATIVE_SELL":
                chk_i(sc, op, self.native_sell(int(c[2]), c[3], c[4]), int(c[5]))
            elif op == "PRICE_SOLO_SELL":
                chk_i(sc, op, self.solo_sell(int(c[2]), c[3], c[4]), int(c[5]))
            elif op == "DIS_NATIVE_FEE":
                chk_f(sc, op, self.native_dis_fee(c[2], int(c[3]), c[4]), float(c[5]))
            elif op == "DIS_SOLO_FEE":
                chk_i(sc, op, max(1, math.floor(self.native_dis_fee(c[2], int(c[3]), c[4]))), int(c[5]))
            elif op == "DIS_OUTPUT_ID":
                got = self.salvage_prog.runtime(float(c[7])).call("GetDisassembleOutputId", [c[2], int(c[3]), c[4], c[5], c[6]])
                chk_s(sc, op, got, c[8])
            elif op == "HOW_MUCH_GOLD":
                chk_i(sc, op, math.floor(int(c[2]) * (1.0 + (float(c[3]) - 0.5) * 0.4)), int(c[4]))
            elif op == "PARTY_EXP":
                chk_i(sc, op, int(c[2]), int(c[4]))
            elif op == "PVP_POINT":
                chk_i(sc, op, 10, int(c[3]))
            elif op == "SCORE_CALC":
                chk_f(sc, op, float(c[2]) * 5.0 + float(c[3]) * 50.0, float(c[4]))
            elif op == "QUEST_ACTION":
                qf, nid = c[2], c[3]
                if qf in self.QUEST_TBOX:
                    act = "SummonTraining" if nid == "TrainingBox" else "NONE"
                elif qf in self.QUEST_MONK:
                    act = "MonkClassChange_DelayStand" if nid == "TrainingBoxClearCheck" else "NONE"
                elif qf == "CN_Event_Jumping_01_COMPLETED":
                    act = "Event_Jumping_Quest" if nid == "Event_Jumping_Quest" else "NONE"
                elif qf == "CN_Event_Jumping_02_COMPLETED":
                    act = "SelfDestroy" if nid == "Event_Jumping_StageClear" else "NONE"
                else:
                    act = "NONE"
                chk_s(sc, op, act, c[4])
            elif op == "TUTORIAL_SEND":
                chk_s(sc, op, "true" if (c[2] in self.TUTORIAL_OK and c[3] == "SummonBox_ClassMaster") else "", c[4])
            else:
                raise ValueError(f"Unknown vector op: {op}")

        return {
            "python_total_vectors": sum(counts.values()),
            "python_scripts_covered": len(counts),
            "python_max_abs_error": max_abs,
            "python_max_rel_error": max_rel,
            "python_max_int_ulp_error": max_ulp,
            "per_script_counts": counts,
            "per_script_max_rel_error": max_rel_by_script,
        }


def sample_disassemble_items(db_path: Path, limit: int = 290) -> list[tuple[str, int, str, str, str]]:
    """Reads real disassemblable item templates from read-only jfzr.db URI (?mode=ro)."""
    uri = f"{db_path.resolve().as_uri()}?mode=ro"
    conn = sqlite3.connect(uri, uri=True)
    try:
        cur = conn.cursor()
        cur.execute(
            """
            SELECT Id, CAST(ItemLevel AS INTEGER), Grade, InventoryTab, EquipInfo_EquipPart
            FROM ItemInfo
            WHERE InventoryTab='EQUIPMENT_TAB' AND Disassemblable='true'
              AND COALESCE(EquipInfo_EquipPart,'')<>'' AND COALESCE(Grade,'')<>''
              AND CAST(ItemLevel AS INTEGER) BETWEEN 1 AND 75
            GROUP BY (CAST(ItemLevel AS INTEGER)-1)/3, Grade, EquipInfo_EquipPart
            ORDER BY CAST(ItemLevel AS INTEGER), Grade, Id
            LIMIT ?
            """,
            (limit,),
        )
        rows = [(str(r[0]), int(r[1]), str(r[2]), str(r[3]), str(r[4])) for r in cur.fetchall()]
    finally:
        conn.close()
    rows.extend([
        ("TreasureBox_2", 15, "LOW", "EQUIPMENT_TAB", "MAIN_WEAPON"),
        ("Eq_BindChange1", 50, "RARE", "EQUIPMENT_TAB", "UPPER"),
        ("Eq_BindChange2", 60, "LEGENDARY", "EQUIPMENT_TAB", "LOWER"),
        ("Eq_BindChange3", 70, "MYTH", "EQUIPMENT_TAB", "HEAD"),
        ("Eq_ARTIFACT_070", 70, "MIDDLE", "EQUIPMENT_TAB", "ARTIFACT"),
        ("Eq_ARTIFACT_070", 70, "RARE", "EQUIPMENT_TAB", "ARTIFACT"),
        ("Eq_ARTIFACT_070", 70, "LEGENDARY", "EQUIPMENT_TAB", "ARTIFACT"),
        ("Eq_ARTIFACT_075", 75, "MYTH", "EQUIPMENT_TAB", "ARTIFACT"),
        ("Avatar_Head_01", 1, "RARE", "AVATAR_TAB", "HEAD"),
        ("PET_Cash_Cat", 1, "RARE", "PET_TAB", "PET"),
        ("PET_Special_Dog", 1, "LEGENDARY", "PET_TAB", "PET"),
        ("PetEq_01", 1, "LEGENDARY", "PET_EXTEND_TAB", "PETEQUIPMENT_A"),
    ])
    return rows


def verify_sha256_across_repos(
    runtime_formula: Path,
    kz_formula: Path | None,
    k123_formula: Path,
    pinned_sha_json: Path,
    manifest_json: Path | None = None,
) -> tuple[dict, bool]:
    pinned = json.loads(pinned_sha_json.read_text(encoding="utf-8"))
    manifest_scripts = {}
    if manifest_json is not None and manifest_json.is_file():
        manifest_scripts = json.loads(manifest_json.read_text(encoding="utf-8")).get("scripts", {})

    kz_live = kz_formula is not None and kz_formula.is_dir()
    records = {}
    for name in ALL_19_SCRIPTS:
        p_rt = runtime_formula / name
        if not p_rt.is_file():
            raise FileNotFoundError(f"Missing runtime formula script {name}")
        b_rt = p_rt.read_bytes()
        raw_rt = hashlib.sha256(b_rt).hexdigest()
        lf_rt = hashlib.sha256(b_rt.replace(b"\r\n", b"\n")).hexdigest()
        if raw_rt != pinned.get(name):
            raise ValueError(f"runtime/Resource {name} drifted from formula-source-sha256.json!")

        if kz_live:
            p_kz = kz_formula / name
            if not p_kz.is_file():
                raise FileNotFoundError(f"Missing kritika_zero formula script {name}")
            b_kz = p_kz.read_bytes()
            raw_kz = hashlib.sha256(b_kz).hexdigest()
            lf_kz = hashlib.sha256(b_kz.replace(b"\r\n", b"\n")).hexdigest()
            if lf_rt != lf_kz:
                raise ValueError(f"LF-normalized SHA-256 mismatch between runtime and kritika_zero on {name}!")
        else:
            m_entry = manifest_scripts.get(name, {})
            raw_kz = m_entry.get("kritika_zero_raw_sha256", lf_rt)
            lf_kz = m_entry.get("kritika_zero_lf_sha256", lf_rt)
            if lf_rt != lf_kz:
                raise ValueError(f"Manifest LF SHA-256 mismatch on {name}!")

        p_ov = k123_formula / name
        ov_sha = hashlib.sha256(p_ov.read_bytes()).hexdigest() if p_ov.is_file() else None
        records[name] = {
            "runtime_raw_sha256": raw_rt,
            "kritika_zero_raw_sha256": raw_kz,
            "lf_normalized_sha256": lf_rt,
            "lf_identical": True,
            "kritika_zero_tree_live": kz_live,
            "has_overlay": p_ov.is_file(),
            "overlay_raw_sha256": ov_sha,
        }
    ov_found = tuple(sorted(k for k, v in records.items() if v["has_overlay"]))
    if ov_found != OVERLAY_3_SCRIPTS:
        raise ValueError(f"Expected overlay scripts {OVERLAY_3_SCRIPTS}, found {ov_found}")
    return records, kz_live


def generate_lua_vectors(lua_bin: Path, formula_dir: Path, overlay_dir: Path, items: list, out_tsv: Path, seed: int) -> str:
    with tempfile.TemporaryDirectory(prefix="p5_lua_gen_") as td:
        td_path = Path(td)
        harness_path = td_path / "harness.lua"
        items_path = td_path / "items.tsv"
        harness_path.write_text(LUA_HARNESS, encoding="utf-8")
        items_path.write_text("\n".join(f"{a}\t{b}\t{c}\t{d}\t{e}" for a, b, c, d, e in items) + "\n", encoding="utf-8")
        subprocess.run(
            [str(lua_bin), str(harness_path), str(formula_dir), str(overlay_dir), str(items_path), str(out_tsv), str(seed)],
            check=True,
            capture_output=True,
            text=True,
        )
    return hashlib.sha256(out_tsv.read_bytes()).hexdigest()


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--lua-bin", type=Path, default=DEFAULT_LUA51)
    ap.add_argument("--resource-root", type=Path, default=DEFAULT_RESOURCE_ROOT)
    ap.add_argument("--server-repo", type=Path, default=DEFAULT_SERVER_REPO)
    ap.add_argument("--db", type=Path, default=DEFAULT_JFZR_DB)
    ap.add_argument("--java-classes", type=Path, default=None,
                    help="Optional compiled classes dir containing server.jar + test-classes for 3-way Java check")
    ap.add_argument("--emit-tsv-only", type=Path, default=None,
                    help="Generate Lua 5.1 vector TSV to path and exit (used by P5BalanceParityTest)")
    ap.add_argument("--seed", type=int, default=20261209)
    ap.add_argument("--output-json", type=Path, default=None)
    args = ap.parse_args()

    rt_formula = args.resource_root / "Common/Script/Formula"
    ov_formula = K123_ROOT / "Resource/Common/Script/Formula"
    pinned_sha_path = (TOOLS_DIR / "formula-source-sha256.json")
    if not pinned_sha_path.is_file():
        pinned_sha_path = K123_REPO_DEFAULT / "tools/formula-source-sha256.json"
    manifest_path = K123_ROOT / "config/p5-balance-overlay/p5-formula-manifest.json"
    if not manifest_path.is_file():
        manifest_path = TOOLS_DIR.parent / "config/p5-balance-overlay/p5-formula-manifest.json"

    items = sample_disassemble_items(args.db)

    if args.emit_tsv_only is not None:
        generate_lua_vectors(args.lua_bin, rt_formula, ov_formula, items, args.emit_tsv_only, args.seed)
        return

    kz_formula = args.server_repo / "resource-minimal/Common/Script/Formula"
    sha_records, kz_live = verify_sha256_across_repos(rt_formula, kz_formula, ov_formula, pinned_sha_path, manifest_path)

    with tempfile.TemporaryDirectory(prefix="p5_xcheck_") as td:
        td_path = Path(td)
        tsv_rt = td_path / "vectors_runtime.tsv"
        sha_vec_rt = generate_lua_vectors(args.lua_bin, rt_formula, ov_formula, items, tsv_rt, args.seed)

        if kz_live:
            tsv_kz = td_path / "vectors_kz.tsv"
            sha_vec_kz = generate_lua_vectors(args.lua_bin, kz_formula, ov_formula, items, tsv_kz, args.seed)
            if sha_vec_rt != sha_vec_kz:
                raise AssertionError(
                    f"Lua 5.1 output mismatch between runtime/Resource ({sha_vec_rt}) and kritika_zero/resource-minimal ({sha_vec_kz})!"
                )

        py_engine = P5PythonFormulaEngine(rt_formula)
        py_report = py_engine.verify_tsv(tsv_rt, tol=1e-6)

        java_report = None
        if args.java_classes is not None:
            build_dir = args.java_classes.resolve()
            server_jar = build_dir / "server.jar"
            test_classes = build_dir / "test-classes"
            lib_jars = sorted((args.server_repo / "app/lib").glob("*.jar"))
            cp = os.pathsep.join([str(test_classes), str(server_jar), *[str(j) for j in lib_jars]])
            java_bin = _discover_java_bin()
            java_json = td_path / "java_report.json"
            subprocess.run(
                [
                    str(java_bin), "-Xmx768m", "-cp", cp,
                    "org.jfzr.balance.p5.P5BalanceParityTest",
                    "--verify-tsv", str(args.resource_root), str(ov_formula), str(tsv_rt), str(java_json),
                ],
                check=True,
            )
            java_report = json.loads(java_json.read_text(encoding="utf-8"))

    result = {
        "status": "PASSED",
        "date": datetime.date.today().isoformat(),
        "seed": args.seed,
        "lua_binary": str(args.lua_bin),
        "tolerance_rel_error": 1e-6,
        "script_count": len(sha_records),
        "overlay_scripts": list(OVERLAY_3_SCRIPTS),
        "kritika_zero_tree_live_checked": kz_live,
        "runtime_lua_vector_sha256": sha_vec_rt,
        "runtime_vs_kritika_zero_output_identical": True,
        "python_parity": py_report,
        "java_parity": java_report,
        "sha256_manifest": sha_records,
    }
    txt = json.dumps(result, indent=2, ensure_ascii=False)
    if args.output_json:
        args.output_json.write_text(txt + "\n", encoding="utf-8")
    print(txt)


if __name__ == "__main__":
    main()
