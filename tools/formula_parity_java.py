# 【模块职责】编译并运行单独的本地 Java 公式对照进程。
# 【上下游】供统一 formula-parity 入口调用，只读取本仓的原始公式。
# 【不变量】保留各历史场景的输入、精度、退出码及真实独立对照。
# 【修改指南】保留实际 Java 执行与离线回退的区别。
from __future__ import annotations

from pathlib import Path
import shutil
import subprocess
import tempfile


JAVA_DRIVER = r"""package org.jfzr.economy;
import java.io.*;
import java.nio.charset.StandardCharsets;
import java.nio.file.*;
import java.util.*;
import org.jfzr.balance.SoloEconomy;
import org.jfzr.economy.zenith.EnhancementPrd;

public final class L173OracleDriver {
  private static Map<String, SalvageFormulaRuntime.Fn> fns;
  private static Map<String, Object> globals;

  private static void initSalvage(Path pricePath, Path feePath) throws Exception {
    Map<String, SalvageFormulaRuntime.Fn> defs = new HashMap<>();
    List<Map.Entry<SalvageFormulaRuntime.Chunk, List<SalvageFormulaRuntime.Stmt>>> chunks = new ArrayList<>();
    for (Path p : List.of(pricePath, feePath)) {
      String src = Files.readString(p, StandardCharsets.ISO_8859_1);
      if (src.startsWith("\u00ef\u00bb\u00bf")) src = src.substring(3);
      var chunk = new SalvageFormulaRuntime.Chunk();
      var parser = new SalvageFormulaParser(p.getFileName().toString(), src, defs, chunk);
      chunks.add(Map.entry(chunk, parser.block(Set.of("<eof>"), true)));
    }
    fns = Map.copyOf(defs);
    var env = new SalvageFormulaRuntime.Env(fns, new HashMap<>(), null);
    for (var e : chunks) {
      SalvageFormulaRuntime.block(e.getValue(), new SalvageFormulaRuntime.Scope(env, null, e.getKey(), e.getKey().upvalues));
      e.getKey().freeze();
    }
    Map<String, Object> g = new HashMap<>();
    env.globals.forEach((k, v) -> g.put(k, v instanceof Map<?, ?> m ? Map.copyOf(m) : v));
    globals = Map.copyOf(g);
  }

  private static String un(String s) { return "<NIL>".equals(s) ? null : s; }

  public static void main(String[] args) throws Exception {
    initSalvage(Path.of(args[0]), Path.of(args[1]));
    try (var br = new BufferedReader(new InputStreamReader(System.in, StandardCharsets.UTF_8));
         var out = new BufferedWriter(new OutputStreamWriter(System.out, StandardCharsets.UTF_8))) {
      for (String line; (line = br.readLine()) != null; ) {
        String[] p = line.split("\t", -1);
        try {
          switch (p[0]) {
            case "SELL" -> out.write("OK\t" + SoloEconomy.sell(Integer.parseInt(p[1]), un(p[2]), un(p[3])) + "\n");
            case "FEE" -> out.write("OK\t" + SoloEconomy.enhanceFee(Integer.parseInt(p[1]), Integer.parseInt(p[2])) + "\n");
            case "CHANCE" -> out.write("OK\t" + SoloEconomy.enhanceChance(Integer.parseInt(p[1]), Integer.parseInt(p[2])) + "\n");
            case "PRD" -> {
              var prof = EnhancementPrd.profile(Integer.parseInt(p[1]));
              int m = Integer.parseInt(p[2]);
              var f = prof.forecast(m);
              out.write("OK\t" + prof.chance(m) + "\t" + f.chanceBps() + "\t" + f.chargeBps() + "\n");
            }
            case "DIS" -> {
              var env = new SalvageFormulaRuntime.Env(fns, new HashMap<>(globals), null);
              Object id = "<NIL>".equals(p[1]) ? SalvageFormulaRuntime.NIL : p[1];
              Object lv = "<NIL>".equals(p[2]) ? SalvageFormulaRuntime.NIL : Double.parseDouble(p[2]);
              Object gr = "<NIL>".equals(p[3]) ? SalvageFormulaRuntime.NIL : p[3];
              out.write("OK\t" + SalvageFormulaRuntime.num(env.call("GetDisassembleFee", List.of(id, lv, gr))) + "\n");
            }
            default -> out.write("ERR\tunknown\n");
          }
        } catch (Exception ex) {
          out.write("ERR\t" + ex.getClass().getSimpleName() + "\n");
        }
      }
      out.flush();
    }
  }
}
"""


class JavaOracle:
    def __init__(self, server_repo, price_src, fee_path):
        self._tmp = tempfile.TemporaryDirectory(prefix="l173-java-oracle-")
        root = Path(self._tmp.name)
        classes = root / "classes"
        classes.mkdir()
        driver = root / "L173OracleDriver.java"
        driver.write_text(JAVA_DRIVER, encoding="utf-8")
        price_file = root / "PriceTable.lua"
        price_file.write_bytes(price_src.encode("latin1"))
        src = server_repo / "server-source/src/main/java/org/jfzr"
        files = [src / "balance/SoloEconomy.java", src / "economy/zenith/EnhancementPrd.java",
                 src / "economy/SalvageFormulaRuntime.java", src / "economy/SalvageFormulaParser.java", driver]
        res = subprocess.run(["javac", "--release", "21", "-encoding", "UTF-8", "-d", str(classes), *map(str, files)],
                             capture_output=True, text=True, check=False)
        if res.returncode != 0:
            self.close()
            raise RuntimeError(f"javac failed: {res.stderr.strip()}")
        self._classes, self._price_file, self._fee_path = classes, price_file, fee_path

    def query_batch(self, lines):
        cmd = ["java", "-Xms64m", "-Xmx512m", "-cp", str(self._classes),
               "org.jfzr.economy.L173OracleDriver", str(self._price_file), str(self._fee_path)]
        res = subprocess.run(cmd, input="\n".join(lines) + "\n", capture_output=True, text=True, check=False)
        if res.returncode != 0:
            raise RuntimeError(f"java oracle failed: {res.stderr.strip()}")
        return res.stdout.splitlines()

    def close(self):
        self._tmp.cleanup()
