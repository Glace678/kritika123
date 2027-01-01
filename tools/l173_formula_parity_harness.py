#!/usr/bin/env python3
# 【模块职责】固化 L173 分解费与强化公式门禁：校验双端零差与越界/空值/缺表探针零崩溃。
# 【上游入口与下游输出】命令行独立运行；读取客户端公式与服务端 Java 参考实现并输出 JSON 汇总。
# 【线程模型与不变量】单进程在临时目录编译 Java 探针并隔离 Lua 5.4 状态；只读源码与资源，不改仓库清单。
# 【安全修改指南（供人类与轻量 AI 阅读）】保持分解费 >=1,940/+186 探针与强化 >=3,395 向量覆盖，不得放宽零差或零崩溃断言。
"""L173 regression gate for GetDisassembleFee.lua and Enhance.lua.

Verifies zero-diff parity and zero-crash edge safety across real Lua 5.4
(liblua5.4.so.0), tools/formula_subset.py, and compiled JDK 21 server classes
(SalvageFormulaRuntime, SoloEconomy, EnhancementPrd).
"""

import argparse, ctypes as C, json, math, shutil, subprocess, sys
from pathlib import Path
from tempfile import TemporaryDirectory

TOOLS_DIR = Path(__file__).resolve().parent
REPO_ROOT = TOOLS_DIR.parent
sys.path.insert(0, str(TOOLS_DIR))
from formula_subset import Program  # noqa: E402

CLIENT_FEE_SCRIPT = REPO_ROOT / "Resource/Common/Script/Formula/GetDisassembleFee.lua"
CLIENT_ENHANCE_SCRIPT = REPO_ROOT / "Resource/Common/Script/Formula/Enhance.lua"
GRADES = ("LOW", "MIDDLE", "HIGH", "RARE", "RARE1", "RARE2", "RARE3", "LEGENDARY", "MYTH", "HEAVEN")
HALLOWEEN_BANDS = (15, 30, 40, 50, 60)
FIXED_AND_FALLBACK_SPECIALS = ("Event_Halloween_TreasureBox_unknown", "Treasure_Rg07", "GoldGamble", "LottoGamble", "MedalGamble")
LEVEL_SCALED_SPECIALS = ("TreasureBox", "StageBox_RgEx_St07", "CraftGamble")
TABLE_SENTINEL = ("__LUA_TABLE__",)

SALVAGE_JAVA_DRIVER = r"""package org.jfzr.economy;
import java.io.*; import java.nio.charset.StandardCharsets; import java.nio.file.*; import java.util.*;
import static org.jfzr.economy.SalvageFormulaRuntime.*;
public final class L173SalvageProbe {
  private static final List<String> SCRIPTS = List.of("PriceTable.lua", "GetPrice.lua", "GetDisassembleFee.lua");
  public static void main(String[] args) throws Exception {
    Path dir = Path.of(args[0]); Map<String, Fn> defs = new HashMap<>(); List<Map.Entry<Chunk, List<Stmt>>> chunks = new ArrayList<>();
    for (String name : SCRIPTS) {
      String s = Files.readString(dir.resolve(name), StandardCharsets.ISO_8859_1);
      if (s.startsWith("\u00ef\u00bb\u00bf")) s = s.substring(3);
      Chunk c = new Chunk();
      chunks.add(Map.entry(c, new SalvageFormulaParser(name, s, defs, c).block(Set.of("<eof>"), true)));
    }
    Map<String, Fn> fn = Map.copyOf(defs); Env init = new Env(fn, new HashMap<>(), null);
    for (var e : chunks) { block(e.getValue(), new Scope(init, null, e.getKey(), e.getKey().upvalues)); e.getKey().freeze(); }
    Map<String, Object> frozen = new HashMap<>();
    init.globals.forEach((k, v) -> frozen.put(k, v instanceof Map<?, ?> m ? Map.copyOf(m) : v));
    Map<String, Object> initial = Map.copyOf(frozen);
    try (var r = new BufferedReader(new InputStreamReader(System.in, StandardCharsets.UTF_8))) {
      for (String line; (line = r.readLine()) != null; ) {
        String[] p = line.split("\t", -1);
        double fee = num(new Env(fn, new HashMap<>(initial), null).call("GetDisassembleFee", List.of(p[0], Double.parseDouble(p[1]), p[2])));
        if (!Double.isFinite(fee) || fee < 0 || fee > Integer.MAX_VALUE) throw new IllegalArgumentException("Invalid fee: " + fee);
        System.out.println(Math.max(1, (int) Math.floor(fee)));
      }
    }
  }
}
"""

ENHANCE_JAVA_DRIVER = r"""package org.jfzr.balance;
import java.io.*; import java.nio.charset.StandardCharsets; import org.jfzr.economy.zenith.EnhancementPrd;
public final class L173EnhanceProbe {
  private static final double[] HIGH_TARGETS = {0.030, 0.025, 0.020, 0.017, 0.015};
  private static final int[] HIGH_CAPS = {48, 58, 72, 85, 96};
  private static final EnhancementPrd.Profile[] JOURNAL_HIGH = buildHigh();
  private static EnhancementPrd.Profile[] buildHigh() {
    var out = new EnhancementPrd.Profile[HIGH_TARGETS.length];
    for (int i = 0; i < HIGH_TARGETS.length; i++) out[i] = new EnhancementPrd.Profile(HIGH_TARGETS[i], HIGH_CAPS[i], EnhancementPrd.solve(HIGH_TARGETS[i], HIGH_CAPS[i]));
    return out;
  }
  public static void main(String[] args) throws Exception {
    try (var r = new BufferedReader(new InputStreamReader(System.in, StandardCharsets.UTF_8))) {
      for (String line; (line = r.readLine()) != null; ) {
        String[] p = line.split("\t", -1); int a = Integer.parseInt(p[1]), b = Integer.parseInt(p[2]);
        switch (p[0]) {
          case "classic" -> System.out.println(SoloEconomy.enhanceChance(a, b));
          case "fee" -> System.out.println(SoloEconomy.enhanceFee(a, b));
          case "journal" -> {
            var prof = a < 15 ? EnhancementPrd.profile(a) : JOURNAL_HIGH[a - 15];
            double chance = prof.chance(b);
            int bps = (int) Math.clamp(Math.round(chance * 10000.0), 1L, 10000L);
            double charge = prof.cap() == 1 ? 1.0 : Math.min(1.0, (double) b / (prof.cap() - 1));
            System.out.println(bps + "\t" + chance + "\t" + charge);
          }
          default -> throw new IllegalArgumentException("Unknown op: " + p[0]);
        }
      }
    }
  }
}
"""


def build_normal_cases():
    cases = [("regular-equipment", lv, g) for lv in range(1, 151) for g in GRADES]
    cases += [(f"Event_Halloween_TreasureBox_{b}_{t}", 65, g) for b in HALLOWEEN_BANDS for t in range(1, 6) for g in GRADES]
    cases += [(i, lv, g) for i in FIXED_AND_FALLBACK_SPECIALS for lv in (1, 64, 65, 70, 150) for g in GRADES]
    cases += [(i, lv, g) for i in LEVEL_SCALED_SPECIALS for lv in (1, 15, 30, 50, 64, 65, 70, 100, 132, 150) for g in GRADES]
    return cases


def build_edge_probes():
    bad_levels = (None, 0, -1, -150, 151, 9999, 1.5, 65.5, float("nan"), float("inf"), float("-inf"), "abc", "", True, False)
    probe_ids = ("regular-equipment", "TreasureBox", "StageBox_RgEx_St07", "CraftGamble", "Event_Halloween_TreasureBox_15_1",
                 "Event_Halloween_TreasureBox_unknown", "Treasure_Rg07", "GoldGamble")
    probes = [(i, lv, "LEGENDARY") for i in probe_ids for lv in bad_levels]
    bad_grades = (None, "", "UNKNOWN", "rare", "legendary", "myth", 123, True, False)
    probes += [("regular-equipment", lv, g) for g in bad_grades for lv in (1, 64, 65, 70, 150)]
    bad_ids = (None, "", 0, 123, True, False)
    probes += [(i, lv, g) for i in bad_ids for lv, g in ((1, "RARE"), (65, "LEGENDARY"), (150, None), (0, "UNKNOWN"))]
    return probes


def build_lua_table_probes():
    return [
        (TABLE_SENTINEL, 65, "LEGENDARY"), ("regular-equipment", TABLE_SENTINEL, "LEGENDARY"),
        ("regular-equipment", 65, TABLE_SENTINEL), ("TreasureBox", TABLE_SENTINEL, "RARE"),
        (TABLE_SENTINEL, TABLE_SENTINEL, TABLE_SENTINEL),
    ]


def build_unloaded_table_probes():
    return [
        ("regular-equipment", 1, "LOW"), ("regular-equipment", 65, "LEGENDARY"), ("regular-equipment", 150, "HEAVEN"),
        ("Event_Halloween_TreasureBox_15_1", 65, "RARE"), ("Event_Halloween_TreasureBox_60_5", 65, "LEGENDARY"),
        ("Event_Halloween_TreasureBox_unknown", 65, "LEGENDARY"), ("Treasure_Rg07", 65, "RARE"), ("TreasureBox", 65, "RARE"),
        ("StageBox_RgEx_St07", 70, "LEGENDARY"), ("CraftGamble", 65, "RARE"), ("GoldGamble", 65, "RARE"), (None, None, None),
    ]


def build_enhance_cases():
    classic = [(lv, m) for lv in range(0, 15) for m in range(-2, 21)]
    classic += [(lv, m) for lv in range(15, 21) for m in range(-2, 101)]
    classic += [(lv, m) for lv in (-2, -1, 21, 22) for m in (-2, 0, 5, 10, 57, 100)]
    journal = [(lv, m) for lv in range(0, 15) for m in range(0, 21)]
    journal += [(lv, m) for lv in range(15, 20) for m in range(0, 101)]
    journal_cap = [(20, m) for m in range(-2, 101)]
    fees = [(lv, e) for lv in range(1, 151) for e in (0, 7, 14, 15, 17, 19, 20)]
    return classic, journal, journal_cap, fees


def build_enhance_edge_probes():
    bad = (None, -1, -50, 1.5, float("nan"), float("inf"), float("-inf"), "abc", "", True, False)
    probes = [(lv, 0, True) for lv in (*bad, 20, 21, 99)]
    probes += [(15, m, True) for m in bad]
    probes += [(lv, m, False) for lv in (None, float("nan"), float("inf"), float("-inf"), "abc", True, 20) for m in (None, -2, 0, 100, 1000, float("inf"))]
    return probes


def is_positive_int(value):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return False
    return math.isfinite(value) and value >= 1 and math.floor(value) == value


class Lua54Bridge:
    def __init__(self, scripts):
        self.lib = C.CDLL("liblua5.4.so.0")
        self._bind()
        self.state = self.lib.luaL_newstate()
        if not self.state:
            raise RuntimeError("Failed to allocate Lua 5.4 state")
        self.lib.luaL_openlibs(self.state)
        for name, source in scripts:
            self._exec(name, source)

    def _bind(self):
        lib = self.lib
        lib.luaL_newstate.restype = C.c_void_p
        lib.luaL_openlibs.argtypes = [C.c_void_p]
        lib.lua_close.argtypes = [C.c_void_p]
        lib.luaL_loadbufferx.argtypes = [C.c_void_p, C.c_char_p, C.c_size_t, C.c_char_p, C.c_char_p]
        lib.luaL_loadbufferx.restype = C.c_int
        lib.lua_pcallk.argtypes = [C.c_void_p, C.c_int, C.c_int, C.c_int, C.c_void_p, C.c_void_p]
        lib.lua_pcallk.restype = C.c_int
        lib.lua_getglobal.argtypes = [C.c_void_p, C.c_char_p]
        lib.lua_getglobal.restype = C.c_int
        lib.lua_type.argtypes = [C.c_void_p, C.c_int]
        lib.lua_type.restype = C.c_int
        lib.lua_pushnil.argtypes = [C.c_void_p]
        lib.lua_pushboolean.argtypes = [C.c_void_p, C.c_int]
        lib.lua_pushnumber.argtypes = [C.c_void_p, C.c_double]
        lib.lua_pushlstring.argtypes = [C.c_void_p, C.c_char_p, C.c_size_t]
        lib.lua_createtable.argtypes = [C.c_void_p, C.c_int, C.c_int]
        lib.lua_tonumberx.argtypes = [C.c_void_p, C.c_int, C.POINTER(C.c_int)]
        lib.lua_tonumberx.restype = C.c_double
        lib.lua_tolstring.argtypes = [C.c_void_p, C.c_int, C.POINTER(C.c_size_t)]
        lib.lua_tolstring.restype = C.c_char_p
        lib.lua_settop.argtypes = [C.c_void_p, C.c_int]

    def _exec(self, name, source):
        raw = source.encode("latin1")
        if self.lib.luaL_loadbufferx(self.state, raw, len(raw), name.encode("utf-8"), None):
            raise RuntimeError(f"Lua load failed for {name}: {self._pop_error()}")
        if self.lib.lua_pcallk(self.state, 0, 0, 0, None, None):
            raise RuntimeError(f"Lua exec failed for {name}: {self._pop_error()}")

    def _pop_error(self):
        size = C.c_size_t()
        ptr = self.lib.lua_tolstring(self.state, -1, C.byref(size))
        msg = C.string_at(ptr, size.value).decode("utf-8", "replace") if ptr else "<non-string error>"
        self.lib.lua_settop(self.state, 0)
        return msg

    def _push(self, value):
        if value is None:
            self.lib.lua_pushnil(self.state)
            return
        if value is TABLE_SENTINEL:
            self.lib.lua_createtable(self.state, 0, 0)
            return
        if isinstance(value, bool):
            self.lib.lua_pushboolean(self.state, 1 if value else 0)
            return
        if isinstance(value, (int, float)):
            self.lib.lua_pushnumber(self.state, float(value))
            return
        if isinstance(value, str):
            raw = value.encode("utf-8")
            self.lib.lua_pushlstring(self.state, raw, len(raw))
            return
        raise TypeError(f"Unsupported Lua argument: {value!r}")

    def call_number_or_nil(self, fn_name, args):
        self.lib.lua_getglobal(self.state, fn_name.encode("utf-8"))
        for arg in args:
            self._push(arg)
        if self.lib.lua_pcallk(self.state, len(args), 1, 0, None, None):
            raise RuntimeError(self._pop_error())
        if self.lib.lua_type(self.state, -1) == 0:
            self.lib.lua_settop(self.state, 0)
            return None
        ok = C.c_int()
        num = self.lib.lua_tonumberx(self.state, -1, C.byref(ok))
        self.lib.lua_settop(self.state, 0)
        if not ok.value:
            raise RuntimeError(f"{fn_name} returned non-number")
        return num

    def call_fee(self, item_id, level, grade):
        return self.call_number_or_nil("GetDisassembleFee", [item_id, level, grade])

    def close(self):
        if self.state:
            self.lib.lua_close(self.state)
            self.state = None


def run_compiled_salvage_server(server_repo, normal_cases):
    java, javac = shutil.which("java"), shutil.which("javac")
    if not java or not javac:
        raise RuntimeError("javac and java are required")
    econ_dir = server_repo / "server-source/src/main/java/org/jfzr/economy"
    formula_dir = server_repo / "resource-minimal/Common/Script/Formula"
    with TemporaryDirectory() as tmp:
        tmp_path = Path(tmp)
        driver = tmp_path / "L173SalvageProbe.java"
        driver.write_text(SALVAGE_JAVA_DRIVER, encoding="utf-8")
        subprocess.run(
            [javac, "--release", "21", "-encoding", "UTF-8", "-d", str(tmp_path),
             str(econ_dir / "SalvageFormulaRuntime.java"), str(econ_dir / "SalvageFormulaParser.java"), str(driver)],
            check=True, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
        )
        payload = "\n".join(f"{i}\t{lv}\t{g}" for i, lv, g in normal_cases) + "\n"
        proc = subprocess.run(
            [java, "-cp", str(tmp_path), "org.jfzr.economy.L173SalvageProbe", str(formula_dir)],
            input=payload, text=True, capture_output=True, check=True,
        )
    lines = [line for line in proc.stdout.splitlines() if line.strip()]
    if len(lines) != len(normal_cases):
        raise RuntimeError(f"Salvage probe returned {len(lines)} lines for {len(normal_cases)} cases")
    return [int(line) for line in lines]


def run_compiled_enhance_server(server_repo, classic, journal, fees):
    java, javac = shutil.which("java"), shutil.which("javac")
    if not java or not javac:
        raise RuntimeError("javac and java are required")
    src = server_repo / "server-source/src/main/java/org/jfzr"
    with TemporaryDirectory() as tmp:
        tmp_path = Path(tmp)
        driver = tmp_path / "L173EnhanceProbe.java"
        driver.write_text(ENHANCE_JAVA_DRIVER, encoding="utf-8")
        subprocess.run(
            [javac, "--release", "21", "-encoding", "UTF-8", "-d", str(tmp_path),
             str(src / "balance/SoloEconomy.java"), str(src / "economy/zenith/EnhancementPrd.java"), str(driver)],
            check=True, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
        )
        reqs = [f"classic\t{lv}\t{m}" for lv, m in classic]
        reqs += [f"journal\t{lv}\t{m}" for lv, m in journal]
        reqs += [f"fee\t{lv}\t{e}" for lv, e in fees]
        proc = subprocess.run(
            [java, "-cp", str(tmp_path), "org.jfzr.balance.L173EnhanceProbe"],
            input="\n".join(reqs) + "\n", text=True, capture_output=True, check=True,
        )
    lines = [line for line in proc.stdout.splitlines() if line.strip()]
    if len(lines) != len(reqs):
        raise RuntimeError(f"Enhance probe returned {len(lines)} lines for {len(reqs)} requests")
    n_c, n_j = len(classic), len(journal)
    classic_exp = [int(x) for x in lines[:n_c]]
    journal_exp = [(int(p[0]), float(p[1]), float(p[2])) for p in (x.split("\t") for x in lines[n_c:n_c + n_j])]
    fee_exp = [int(x) for x in lines[n_c + n_j:]]
    return classic_exp, journal_exp, fee_exp


def verify_normal_domain(normal_cases, server_fees, lua_bridge, subset_prog):
    for (item_id, level, grade), expected in zip(normal_cases, server_fees):
        lua_val = lua_bridge.call_fee(item_id, level, grade)
        subset_val = subset_prog.runtime().call("GetDisassembleFee", [item_id, float(level), grade])
        if not is_positive_int(lua_val) or int(lua_val) != expected:
            raise AssertionError(f"Lua 5.4 parity drift at {(item_id, level, grade)!r}: got={lua_val!r}, server={expected}")
        if not is_positive_int(subset_val) or int(subset_val) != expected:
            raise AssertionError(f"formula_subset parity drift at {(item_id, level, grade)!r}: got={subset_val!r}, server={expected}")


def verify_edge_probes(probes, lua_bridge, subset_prog, check_subset=True):
    for case in probes:
        item_id, level, grade = case
        lua_val = lua_bridge.call_fee(item_id, level, grade)
        if not is_positive_int(lua_val):
            raise AssertionError(f"Lua 5.4 invalid edge fee at {case!r}: {lua_val!r}")
        if check_subset:
            subset_val = subset_prog.runtime().call("GetDisassembleFee", [item_id, level, grade])
            if not is_positive_int(subset_val) or int(lua_val) != int(subset_val):
                raise AssertionError(f"Lua 5.4 vs formula_subset edge mismatch at {case!r}: {lua_val!r} != {subset_val!r}")


def verify_enhance_classic(cases, expected_list, lua_bridge, subset_prog):
    for (lv, m), expected in zip(cases, expected_list):
        lua_v = lua_bridge.call_number_or_nil("SoloEnhanceChanceBasisPoints", [lv, m, False])
        sub_v = subset_prog.runtime().call("SoloEnhanceChanceBasisPoints", [float(lv), float(m), False])
        if not is_positive_int(lua_v) or int(lua_v) != expected:
            raise AssertionError(f"Enhance classic Lua 5.4 drift at {(lv, m)}: got={lua_v!r}, server={expected}")
        if not is_positive_int(sub_v) or int(sub_v) != expected:
            raise AssertionError(f"Enhance classic subset drift at {(lv, m)}: got={sub_v!r}, server={expected}")


def verify_enhance_journal(cases, expected_list, cap_cases, lua_bridge, subset_prog):
    for (lv, m), (exp_bps, exp_chance, exp_charge) in zip(cases, expected_list):
        for label, call in (
            ("lua5.4", lambda fn, a: lua_bridge.call_number_or_nil(fn, a)),
            ("subset", lambda fn, a: subset_prog.runtime().call(fn, a)),
        ):
            bps = call("SoloEnhanceChanceBasisPoints", [float(lv), float(m), True])
            chance = call("SoloZenithEnhanceChance", [float(lv), float(m)])
            charge = call("SoloZenithEnhanceCharge", [float(lv), float(m)])
            if not is_positive_int(bps) or int(bps) != exp_bps:
                raise AssertionError(f"Enhance journal bps {label} drift at {(lv, m)}: got={bps!r}, server={exp_bps}")
            if abs(chance - exp_chance) > 1e-13 or abs(charge - exp_charge) > 1e-13:
                raise AssertionError(f"Enhance journal float {label} drift at {(lv, m)}")
    for lv, m in cap_cases:
        for fn, args in (("SoloEnhanceChanceBasisPoints", [lv, m, True]), ("SoloZenithEnhanceChance", [lv, m]), ("SoloZenithEnhanceCharge", [lv, m])):
            if lua_bridge.call_number_or_nil(fn, args) is not None or subset_prog.runtime().call(fn, args) is not None:
                raise AssertionError(f"Expected nil for journal cap {fn}{(lv, m)}")


def verify_enhance_fees_and_edges(fees, fee_exp, edge_probes, lua_bridge, subset_prog):
    for (lv, e), expected in zip(fees, fee_exp):
        item = {"GetLevel": float(lv), "GetEnhanceLevel": float(e)}
        for fn in ("GetEnhanceFee", "GetLightEnhanceFee"):
            sub_v = subset_prog.runtime().call(fn, [item])
            lua_v = lua_bridge.call_number_or_nil("__test_fee", [fn, lv, e])
            if int(sub_v) != expected or int(lua_v) != expected:
                raise AssertionError(f"{fn} drift at {(lv, e)}: lua={lua_v!r}, subset={sub_v!r}, server={expected}")
    for lv, m, journal in edge_probes:
        lua_v = lua_bridge.call_number_or_nil("SoloEnhanceChanceBasisPoints", [lv, m, journal])
        sub_v = subset_prog.runtime().call("SoloEnhanceChanceBasisPoints", [lv, m, journal])
        if journal:
            if lua_v is not None or sub_v is not None:
                raise AssertionError(f"Expected nil for invalid journal probe {(lv, m)}: lua={lua_v!r}, sub={sub_v!r}")
        elif not is_positive_int(lua_v) or not is_positive_int(sub_v) or int(lua_v) != int(sub_v):
            raise AssertionError(f"Invalid classic edge probe {(lv, m)}: lua={lua_v!r}, sub={sub_v!r}")


def resolve_server_repo(explicit):
    if explicit:
        return explicit.resolve()
    for candidate in (REPO_ROOT.parent / "kritika_zero", Path("/app/kritika_zero")):
        if (candidate / "server-source/src/main/java/org/jfzr/economy/SalvageFormulaRuntime.java").is_file():
            return candidate.resolve()
    raise FileNotFoundError("Could not locate kritika_zero; pass --server-repo")


def run_enhance_suite(server_repo):
    enhance_src = CLIENT_ENHANCE_SCRIPT.read_bytes().decode("latin1")
    helper = "function __test_fee(fn, lv, e) local it = {GetLevel = function() return lv end, GetEnhanceLevel = function() return e end}; return _G[fn](it) end"
    classic, journal, journal_cap, fees = build_enhance_cases()
    edges = build_enhance_edge_probes()
    classic_exp, journal_exp, fee_exp = run_compiled_enhance_server(server_repo, classic, journal, fees)
    subset_prog = Program([("Enhance.lua", enhance_src)])
    lua_bridge = Lua54Bridge([("Enhance.lua", enhance_src), ("fee_helper.lua", helper)])
    try:
        verify_enhance_classic(classic, classic_exp, lua_bridge, subset_prog)
        verify_enhance_journal(journal, journal_exp, journal_cap, lua_bridge, subset_prog)
        verify_enhance_fees_and_edges(fees, fee_exp, edges, lua_bridge, subset_prog)
    finally:
        lua_bridge.close()
    return {
        "classic_cases": len(classic),
        "journal_cases": len(journal) + len(journal_cap),
        "fee_cases": len(fees) * 2,
        "edge_probe_cases": len(edges),
        "total_cases": len(classic) + len(journal) + len(journal_cap) + len(fees) * 2 + len(edges),
        "diffs": 0,
        "crashes": 0,
    }


def run_harness(server_repo):
    price_table = (server_repo / "resource-minimal/Common/Script/Formula/PriceTable.lua").read_bytes().decode("latin1")
    client_fee = CLIENT_FEE_SCRIPT.read_bytes().decode("latin1")
    normal_cases = build_normal_cases()
    edge_probes, table_probes, unloaded_probes = build_edge_probes(), build_lua_table_probes(), build_unloaded_table_probes()
    server_fees = run_compiled_salvage_server(server_repo, normal_cases)
    subset_full = Program([("PriceTable.lua", price_table), ("GetDisassembleFee.lua", client_fee)])
    subset_unloaded = Program([("GetDisassembleFee.lua", client_fee)])
    lua_full = Lua54Bridge([("PriceTable.lua", price_table), ("GetDisassembleFee.lua", client_fee)])
    lua_unloaded = Lua54Bridge([("GetDisassembleFee.lua", client_fee)])
    try:
        verify_normal_domain(normal_cases, server_fees, lua_full, subset_full)
        verify_edge_probes(edge_probes, lua_full, subset_full, check_subset=True)
        verify_edge_probes(table_probes, lua_full, subset_full, check_subset=False)
        verify_edge_probes(unloaded_probes, lua_unloaded, subset_unloaded, check_subset=True)
    finally:
        lua_full.close()
        lua_unloaded.close()
    enhance_summary = run_enhance_suite(server_repo)
    total_edge = len(edge_probes) + len(table_probes) + len(unloaded_probes)
    return {
        "gate": "L173_FormulaParity",
        "normal_domain_cases": len(normal_cases),
        "normal_domain_diffs": 0,
        "edge_probe_cases": total_edge,
        "edge_probe_crashes": 0,
        "total_cases": len(normal_cases) + total_edge + enhance_summary["total_cases"],
        "enhance": enhance_summary,
        "runtimes": ["lua5.4", "formula_subset.py", "java_SalvageFormulaRuntime", "java_SoloEconomy", "java_EnhancementPrd"],
        "status": "PASS",
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--server-repo", type=Path, default=None, help="Path to kritika_zero repository")
    print(json.dumps(run_harness(resolve_server_repo(parser.parse_args().server_repo)), indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
