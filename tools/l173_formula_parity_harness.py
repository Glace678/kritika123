#!/usr/bin/env python3
# 【模块职责】固化 L173 分解费公式门禁：校验正常域双端零差与越界/空值/缺表探针零崩溃。
# 【上游入口与下游输出】命令行独立运行；读取客户端公式与服务端 SalvageFormulaRuntime 并输出 JSON 汇总。
# 【线程模型与不变量】单进程在临时目录编译 Java 探针并隔离 Lua 5.4 状态；只读源码与资源，不改仓库清单。
# 【安全修改指南（供人类与轻量 AI 阅读）】保持正常域覆盖 >=1,940 与边界探针 >=186，不得放宽零差或零崩溃断言。
"""L173 regression gate for Resource/Common/Script/Formula/GetDisassembleFee.lua.

Verifies:
1. Strict zero-diff parity across >= 1,940 normal-domain cases between:
   - Client GetDisassembleFee.lua executed in real Lua 5.4 (liblua5.4.so.0)
   - Client GetDisassembleFee.lua executed in tools/formula_subset.py
   - Compiled Java server SalvageFormulaRuntime/SalvageFormulaParser on stock formulas
2. Zero crashes and positive integer (>= 1) results across >= 186 edge probes
   (nil, out-of-bounds/fractional/NaN/+-inf levels, unknown/lowercase/non-string
   grades, nil/non-string/table IDs, and unloaded PriceTable.lua).
"""

from formula_parity_reference import GRADES
import argparse
import ctypes as C
from contextlib import closing
from ctypes.util import find_library
import json
import math
import shutil
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

TOOLS_DIR = Path(__file__).resolve().parent
REPO_ROOT = TOOLS_DIR.parent
sys.path.insert(0, str(TOOLS_DIR))
from formula_subset import Program  # noqa: E402

CLIENT_FEE_SCRIPT = REPO_ROOT / "Resource/Common/Script/Formula/GetDisassembleFee.lua"
HALLOWEEN_BANDS = (15, 30, 40, 50, 60)
FIXED_AND_FALLBACK_SPECIALS = (
    "Event_Halloween_TreasureBox_unknown",
    "Treasure_Rg07",
    "GoldGamble",
    "LottoGamble",
    "MedalGamble",
)
LEVEL_SCALED_SPECIALS = (
    "TreasureBox",
    "StageBox_RgEx_St07",
    "CraftGamble",
)
TABLE_SENTINEL = ("__LUA_TABLE__",)

JAVA_DRIVER = r"""package org.jfzr.economy;

import java.io.BufferedReader;
import java.io.InputStreamReader;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.util.*;
import static org.jfzr.economy.SalvageFormulaRuntime.*;

public final class L173SalvageProbe {
  private static final List<String> SCRIPTS =
      List.of("PriceTable.lua", "GetPrice.lua", "GetDisassembleFee.lua");

  public static void main(String[] args) throws Exception {
    Path formulaDir = Path.of(args[0]);
    Map<String, Fn> defs = new HashMap<>();
    List<Map.Entry<Chunk, List<Stmt>>> chunks = new ArrayList<>();
    for (String name : SCRIPTS) {
      String source = Files.readString(formulaDir.resolve(name), StandardCharsets.ISO_8859_1);
      if (source.startsWith("\u00ef\u00bb\u00bf")) {
        source = source.substring(3);
      }
      Chunk chunk = new Chunk();
      SalvageFormulaParser parser = new SalvageFormulaParser(name, source, defs, chunk);
      chunks.add(Map.entry(chunk, parser.block(Set.of("<eof>"), true)));
    }
    Map<String, Fn> fn = Map.copyOf(defs);
    Env initEnv = new Env(fn, new HashMap<>(), null);
    for (var entry : chunks) {
      block(entry.getValue(), new Scope(initEnv, null, entry.getKey(), entry.getKey().upvalues));
      entry.getKey().freeze();
    }
    Map<String, Object> frozen = new HashMap<>();
    initEnv.globals.forEach((k, v) -> frozen.put(k, v instanceof Map<?, ?> m ? Map.copyOf(m) : v));
    Map<String, Object> initial = Map.copyOf(frozen);
    try (var reader = new BufferedReader(new InputStreamReader(System.in, StandardCharsets.UTF_8))) {
      for (String line; (line = reader.readLine()) != null; ) {
        String[] parts = line.split("\t", -1);
        Env env = new Env(fn, new HashMap<>(initial), null);
        Object raw = env.call("GetDisassembleFee", List.of(parts[0], Double.parseDouble(parts[1]), parts[2]));
        double fee = num(raw);
        if (!Double.isFinite(fee) || fee < 0 || fee > Integer.MAX_VALUE) {
          throw new IllegalArgumentException("Invalid server fee: " + fee);
        }
        System.out.println(Math.max(1, (int) Math.floor(fee)));
      }
    }
  }
}
"""


def build_normal_cases():
    cases = []
    for level in range(1, 151):
        for grade in GRADES:
            cases.append(("regular-equipment", level, grade))
    for band in HALLOWEEN_BANDS:
        for tier in range(1, 6):
            item_id = f"Event_Halloween_TreasureBox_{band}_{tier}"
            for grade in GRADES:
                cases.append((item_id, 65, grade))
    for item_id in FIXED_AND_FALLBACK_SPECIALS:
        for level in (1, 64, 65, 70, 150):
            for grade in GRADES:
                cases.append((item_id, level, grade))
    for item_id in LEVEL_SCALED_SPECIALS:
        for level in (1, 15, 30, 50, 64, 65, 70, 100, 132, 150):
            for grade in GRADES:
                cases.append((item_id, level, grade))
    return cases


def build_edge_probes():
    probes = []
    bad_levels = (
        None,
        0,
        -1,
        -150,
        151,
        9999,
        1.5,
        65.5,
        float("nan"),
        float("inf"),
        float("-inf"),
        "abc",
        "",
        True,
        False,
    )
    probe_ids = (
        "regular-equipment",
        "TreasureBox",
        "StageBox_RgEx_St07",
        "CraftGamble",
        "Event_Halloween_TreasureBox_15_1",
        "Event_Halloween_TreasureBox_unknown",
        "Treasure_Rg07",
        "GoldGamble",
    )
    for item_id in probe_ids:
        for level in bad_levels:
            probes.append((item_id, level, "LEGENDARY"))
    bad_grades = (None, "", "UNKNOWN", "rare", "legendary", "myth", 123, True, False)
    for grade in bad_grades:
        for level in (1, 64, 65, 70, 150):
            probes.append(("regular-equipment", level, grade))
    bad_ids = (None, "", 0, 123, True, False)
    for item_id in bad_ids:
        for level, grade in ((1, "RARE"), (65, "LEGENDARY"), (150, None), (0, "UNKNOWN")):
            probes.append((item_id, level, grade))
    return probes


def build_lua_table_probes():
    return [
        (TABLE_SENTINEL, 65, "LEGENDARY"),
        ("regular-equipment", TABLE_SENTINEL, "LEGENDARY"),
        ("regular-equipment", 65, TABLE_SENTINEL),
        ("TreasureBox", TABLE_SENTINEL, "RARE"),
        (TABLE_SENTINEL, TABLE_SENTINEL, TABLE_SENTINEL),
    ]


def build_unloaded_table_probes():
    return [
        ("regular-equipment", 1, "LOW"),
        ("regular-equipment", 65, "LEGENDARY"),
        ("regular-equipment", 150, "HEAVEN"),
        ("Event_Halloween_TreasureBox_15_1", 65, "RARE"),
        ("Event_Halloween_TreasureBox_60_5", 65, "LEGENDARY"),
        ("Event_Halloween_TreasureBox_unknown", 65, "LEGENDARY"),
        ("Treasure_Rg07", 65, "RARE"),
        ("TreasureBox", 65, "RARE"),
        ("StageBox_RgEx_St07", 70, "LEGENDARY"),
        ("CraftGamble", 65, "RARE"),
        ("GoldGamble", 65, "RARE"),
        (None, None, None),
    ]


def is_positive_int(value):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return False
    return math.isfinite(value) and value >= 1 and math.floor(value) == value


class Lua54Bridge:
    def __init__(self, scripts):
        library = find_library("lua54" if sys.platform == "win32" else "lua5.4")
        if library is None and sys.platform.startswith("linux"):
            library = "liblua5.4.so.0"
        if library is None:
            raise OSError("找不到与当前 Python 同架构的 Lua 5.4 原生库")
        self.lib = C.CDLL(library)
        self._bind()
        self.state = self.lib.luaL_newstate()
        if not self.state:
            raise RuntimeError("Failed to allocate Lua 5.4 state")
        try:
            self.lib.luaL_openlibs(self.state)
            for name, source in scripts:
                self._exec(name, source)
        except BaseException:
            self.close()
            raise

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
        elif value is TABLE_SENTINEL:
            self.lib.lua_createtable(self.state, 0, 0)
        elif isinstance(value, bool):
            self.lib.lua_pushboolean(self.state, 1 if value else 0)
        elif isinstance(value, (int, float)):
            self.lib.lua_pushnumber(self.state, float(value))
        elif isinstance(value, str):
            raw = value.encode("utf-8")
            self.lib.lua_pushlstring(self.state, raw, len(raw))
        else:
            raise TypeError(f"Unsupported Lua argument: {value!r}")

    def call_fee(self, item_id, level, grade):
        self.lib.lua_getglobal(self.state, b"GetDisassembleFee")
        self._push(item_id)
        self._push(level)
        self._push(grade)
        if self.lib.lua_pcallk(self.state, 3, 1, 0, None, None):
            raise RuntimeError(self._pop_error())
        ok = C.c_int()
        num = self.lib.lua_tonumberx(self.state, -1, C.byref(ok))
        self.lib.lua_settop(self.state, 0)
        if not ok.value:
            raise RuntimeError("GetDisassembleFee returned non-number")
        return num

    def close(self):
        if self.state:
            self.lib.lua_close(self.state)
            self.state = None


def run_compiled_server(server_repo, normal_cases):
    java = shutil.which("java")
    javac = shutil.which("javac")
    if not java or not javac:
        raise RuntimeError("javac and java are required to compile SalvageFormulaRuntime")
    econ_dir = server_repo / "server-source/src/main/java/org/jfzr/economy"
    formula_dir = server_repo / "resource-minimal/Common/Script/Formula"
    with TemporaryDirectory() as tmp:
        tmp_path = Path(tmp)
        driver = tmp_path / "L173SalvageProbe.java"
        driver.write_text(JAVA_DRIVER, encoding="utf-8")
        compile_cmd = [
            javac,
            "--release",
            "21",
            "-encoding",
            "UTF-8",
            "-d",
            str(tmp_path),
            str(econ_dir / "SalvageFormulaRuntime.java"),
            str(econ_dir / "SalvageFormulaParser.java"),
            str(driver),
        ]
        subprocess.run(compile_cmd, check=True, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        payload = "\n".join(f"{i}\t{lv}\t{g}" for i, lv, g in normal_cases) + "\n"
        proc = subprocess.run(
            [java, "-cp", str(tmp_path), "org.jfzr.economy.L173SalvageProbe", str(formula_dir)],
            input=payload,
            text=True,
            capture_output=True,
            check=True,
        )
    lines = [line for line in proc.stdout.splitlines() if line.strip()]
    if len(lines) != len(normal_cases):
        raise RuntimeError(f"Server probe returned {len(lines)} lines for {len(normal_cases)} cases")
    return [int(line) for line in lines]


def verify_normal_domain(normal_cases, server_fees, lua_bridge, subset_prog):
    for (item_id, level, grade), expected in zip(normal_cases, server_fees):
        lua_val = lua_bridge.call_fee(item_id, level, grade)
        subset_val = subset_prog.runtime().call("GetDisassembleFee", [item_id, float(level), grade])
        if not is_positive_int(lua_val) or int(lua_val) != expected:
            raise AssertionError(
                f"Lua 5.4 parity drift at {(item_id, level, grade)!r}: got={lua_val!r}, server={expected}"
            )
        if not is_positive_int(subset_val) or int(subset_val) != expected:
            raise AssertionError(
                f"formula_subset parity drift at {(item_id, level, grade)!r}: got={subset_val!r}, server={expected}"
            )


def verify_edge_probes(probes, lua_bridge, subset_prog, check_subset=True):
    for case in probes:
        item_id, level, grade = case
        lua_val = lua_bridge.call_fee(item_id, level, grade)
        if not is_positive_int(lua_val):
            raise AssertionError(f"Lua 5.4 invalid edge fee at {case!r}: {lua_val!r}")
        if check_subset:
            subset_val = subset_prog.runtime().call("GetDisassembleFee", [item_id, level, grade])
            if not is_positive_int(subset_val):
                raise AssertionError(f"formula_subset invalid edge fee at {case!r}: {subset_val!r}")
            if int(lua_val) != int(subset_val):
                raise AssertionError(
                    f"Lua 5.4 vs formula_subset edge mismatch at {case!r}: {lua_val!r} != {subset_val!r}"
                )


def resolve_server_repo(explicit):
    if explicit:
        return explicit.resolve()
    for candidate in (REPO_ROOT.parent / "kritika_zero", Path("/app/kritika_zero")):
        if (candidate / "server-source/src/main/java/org/jfzr/economy/SalvageFormulaRuntime.java").is_file():
            return candidate.resolve()
    raise FileNotFoundError("Could not locate kritika_zero; pass --server-repo")


def run_harness(server_repo):
    price_table = (server_repo / "resource-minimal/Common/Script/Formula/PriceTable.lua").read_bytes().decode("latin1")
    client_fee = CLIENT_FEE_SCRIPT.read_bytes().decode("latin1")
    normal_cases = build_normal_cases()
    edge_probes = build_edge_probes()
    table_probes = build_lua_table_probes()
    unloaded_probes = build_unloaded_table_probes()

    server_fees = run_compiled_server(server_repo, normal_cases)
    subset_full = Program([("PriceTable.lua", price_table), ("GetDisassembleFee.lua", client_fee)])
    subset_unloaded = Program([("GetDisassembleFee.lua", client_fee)])

    full_scripts = [("PriceTable.lua", price_table), ("GetDisassembleFee.lua", client_fee)]
    with closing(Lua54Bridge(full_scripts)) as lua_full, closing(Lua54Bridge(full_scripts[1:])) as lua_unloaded:
        verify_normal_domain(normal_cases, server_fees, lua_full, subset_full)
        verify_edge_probes(edge_probes, lua_full, subset_full, check_subset=True)
        verify_edge_probes(table_probes, lua_full, subset_full, check_subset=False)
        verify_edge_probes(unloaded_probes, lua_unloaded, subset_unloaded, check_subset=True)

    total_edge = len(edge_probes) + len(table_probes) + len(unloaded_probes)
    return {
        "gate": "L173_GetDisassembleFee",
        "normal_domain_cases": len(normal_cases),
        "normal_domain_diffs": 0,
        "edge_probe_cases": total_edge,
        "edge_probe_crashes": 0,
        "total_cases": len(normal_cases) + total_edge,
        "runtimes": ["lua5.4", "formula_subset.py", "java_SalvageFormulaRuntime"],
        "status": "PASS",
    }


SUITES = {"prices": "formula_parity_prices", "five": "formula_parity_five", "vectors": "formula_parity_vectors"}


def run_suite(suite, args):
    if suite != "fees":
        from importlib import import_module
        return int(import_module(SUITES[suite]).main(args) or 0)
    parser = argparse.ArgumentParser(description="对照真实 Lua 5.4 与服务端的分解费公式")
    parser.add_argument("--server-repo", type=Path, default=None)
    opts = parser.parse_args(args)
    print(json.dumps(run_harness(resolve_server_repo(opts.server_repo)), indent=2, ensure_ascii=False))
    return 0


def register(commands):
    cmd = commands.add_parser("formula-parity", help="校验费用、强化售价、五公式或万向量")
    cmd.add_argument("suite", choices=("fees", *SUITES))
    cmd.add_argument("arguments", nargs=argparse.REMAINDER, help="所选场景的选项，如 --strict-all")
    cmd.set_defaults(run=lambda opts: run_suite(opts.suite, opts.arguments))


def main(argv=None):
    args = list(sys.argv[1:] if argv is None else argv)
    if args and args[0] in ("fees", *SUITES):
        return run_suite(args[0], args[1:])
    return run_suite("fees", args)


if __name__ == "__main__":
    raise SystemExit(main())
