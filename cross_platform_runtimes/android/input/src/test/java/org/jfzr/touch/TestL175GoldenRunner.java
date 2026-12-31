/* 【模块职责】L175 跨端黄金轨迹回放执行器，驱动真实 Android TouchController 逐帧输出状态与千轮压测统计。
 * 【上游入口与下游输出】从文件路径或标准输入读取 JSONL 轨迹指令；逐行输出 JSON 状态供跨端 0 偏差比对。
 * 【线程模型与不变量】单线程确定性执行，兼容 Java 8/21 与 -Xlint:all,-options -Werror，不修改生产代码。
 */

package org.jfzr.touch;

import java.io.BufferedReader;
import java.io.FileInputStream;
import java.io.IOException;
import java.io.InputStreamReader;
import java.nio.charset.StandardCharsets;
import java.util.Arrays;
import java.util.HashMap;
import java.util.Locale;
import java.util.Map;
import java.util.Random;

public final class TestL175GoldenRunner {
  private TouchLayout layout;
  private TouchController control;
  private final TouchTrace trace = new TouchTrace();
  private final TouchCommand polled = new TouchCommand();

  private static String roleName(int slot) {
    if (slot == TouchLayout.STICK) {
      return "stick";
    }
    if (slot == TouchLayout.LOOK) {
      return "camera";
    }
    if (slot == TouchLayout.PASSIVE) {
      return "edge";
    }
    if (slot == TouchLayout.CORE) {
      return "core";
    }
    if (slot == TouchLayout.DODGE) {
      return "dodge";
    }
    if (slot >= 0 && slot < TouchLayout.SKILLS) {
      return "skill" + slot;
    }
    return "none";
  }

  private static Map<String, String> parseFlatJson(String line) {
    Map<String, String> map = new HashMap<String, String>();
    String trimmed = line.trim();
    if (trimmed.length() < 2 || trimmed.charAt(0) != '{' || trimmed.charAt(trimmed.length() - 1) != '}') {
      throw new IllegalArgumentException("Invalid JSONL line: " + line);
    }
    int i = 1;
    int end = trimmed.length() - 1;
    while (i < end) {
      while (i < end && (trimmed.charAt(i) == ' ' || trimmed.charAt(i) == ',' || trimmed.charAt(i) == '\t')) {
        ++i;
      }
      if (i >= end) {
        break;
      }
      if (trimmed.charAt(i) != '"') {
        throw new IllegalArgumentException("Expected quoted key at index " + i + " in: " + line);
      }
      int keyStart = ++i;
      while (i < end && trimmed.charAt(i) != '"') {
        ++i;
      }
      String key = trimmed.substring(keyStart, i);
      ++i; // skip closing quote
      while (i < end && (trimmed.charAt(i) == ' ' || trimmed.charAt(i) == ':' || trimmed.charAt(i) == '\t')) {
        ++i;
      }
      String value;
      if (i < end && trimmed.charAt(i) == '"') {
        int valStart = ++i;
        while (i < end && trimmed.charAt(i) != '"') {
          ++i;
        }
        value = trimmed.substring(valStart, i);
        ++i;
      } else {
        int valStart = i;
        while (i < end && trimmed.charAt(i) != ',' && trimmed.charAt(i) != ' ' && trimmed.charAt(i) != '\t') {
          ++i;
        }
        value = trimmed.substring(valStart, i);
      }
      map.put(key, value);
    }
    return map;
  }

  private static float getFloat(Map<String, String> m, String key) {
    return Float.parseFloat(m.get(key));
  }

  private static int getInt(Map<String, String> m, String key) {
    return Integer.parseInt(m.get(key));
  }

  private static long getLong(Map<String, String> m, String key) {
    return Long.parseLong(m.get(key));
  }

  private static String fmt(double v) {
    if (v == 0.0) {
      return "0";
    }
    return String.format(Locale.ROOT, "%.12g", Double.valueOf(v));
  }

  private void initController(float left, float top, float right, float bottom) {
    layout = new TouchLayout(left, top, right, bottom);
    TouchProjection field = new TouchProjection(
        TouchProjection.grid(2, 2, 10000.0, new float[4]), 5000.0, 5000.0, 100.0);
    control = new TouchController(layout, TouchOracle.paths(), field);
    trace.length = 0;
    trace.selected = 0;
    trace.time = 0;
  }

  private String formatState(
      String op, boolean ok, String hitRole, long queryTime,
      long polledSerial, int polledSlot, long dispatchNs) {
    boolean sp = control.sprinting(queryTime);
    return "{\"op\":\"" + op + "\""
        + ",\"ok\":" + ok
        + ",\"hitRole\":\"" + hitRole + "\""
        + ",\"motionX\":" + fmt(control.motionX())
        + ",\"motionZ\":" + fmt(control.motionZ())
        + ",\"sprinting\":" + sp
        + ",\"activeMask\":" + control.activeMask()
        + ",\"lastSerial\":" + control.lastSerial()
        + ",\"polledSerial\":" + polledSerial
        + ",\"polledSlot\":" + polledSlot
        + ",\"dispatchNs\":" + dispatchNs
        + "}";
  }

  private String runStress(int rounds, long seed) {
    if (layout == null || control == null) {
      initController(12f, 12f, 768f, 388f);
    }
    Random rng = new Random(seed);
    long[] timings = new long[rounds * 16];
    int timingCount = 0;
    int ghosts = 0;
    int lockouts = 0;
    long now = 1000L;

    float[] fingerX = new float[5];
    float[] fingerY = new float[5];
    int[] fingerIds = new int[] {0, 1, 2, 3, 4};

    for (int r = 0; r < rounds; ++r) {
      control.cancel();
      trace.length = 0;
      trace.selected = 0;

      // Finger 0: stick (left half), Finger 1: camera (open right), Fingers 2..4: skills 0, 1, 2
      fingerX[0] = 40f + rng.nextFloat() * 300f;
      fingerY[0] = 40f + rng.nextFloat() * 300f;
      fingerX[1] = 440f + rng.nextFloat() * 80f;
      fingerY[1] = 40f + rng.nextFloat() * 120f;
      fingerX[2] = layout.x(0);
      fingerY[2] = layout.y(0);
      fingerX[3] = layout.x(1);
      fingerY[3] = layout.y(1);
      fingerX[4] = layout.x(2);
      fingerY[4] = layout.y(2);

      // 5 concurrent downs
      for (int f = 0; f < 5; ++f) {
        now += 4L;
        trace.time = now;
        trace.down(fingerIds[f], fingerX[f], fingerY[f]);
        long t0 = System.nanoTime();
        boolean ok = control.dispatch(trace);
        long dt = System.nanoTime() - t0;
        if (timingCount < timings.length) {
          timings[timingCount++] = dt;
        }
        if (!ok) {
          ++lockouts;
        }
      }

      // 3 concurrent multi-touch move frames
      for (int step = 0; step < 3; ++step) {
        now += 16L;
        trace.time = now;
        for (int f = 0; f < 5; ++f) {
          float dx = (rng.nextFloat() - 0.5f) * 80f;
          float dy = (rng.nextFloat() - 0.5f) * 80f;
          trace.move(fingerIds[f], fingerX[f] + dx, fingerY[f] + dy);
        }
        trace.moved();
        long t0 = System.nanoTime();
        boolean ok = control.dispatch(trace);
        long dt = System.nanoTime() - t0;
        if (timingCount < timings.length) {
          timings[timingCount++] = dt;
        }
        if (!ok) {
          ++lockouts;
        }
      }

      // Random cancel in ~40% of rounds, otherwise clean 5-finger lifts
      if (rng.nextInt(10) < 4) {
        now += 8L;
        long t0 = System.nanoTime();
        control.cancel();
        long dt = System.nanoTime() - t0;
        if (timingCount < timings.length) {
          timings[timingCount++] = dt;
        }
        trace.length = 0;
      } else {
        for (int f = 4; f >= 0; --f) {
          now += 4L;
          trace.time = now;
          trace.lift(fingerIds[f]);
          long t0 = System.nanoTime();
          boolean ok = control.dispatch(trace);
          long dt = System.nanoTime() - t0;
          if (timingCount < timings.length) {
            timings[timingCount++] = dt;
          }
          trace.finish();
          if (!ok) {
            ++lockouts;
          }
        }
      }

      while (control.poll(polled)) {
        // drain queue
      }

      if (control.activeMask() != 0L
          || control.motionX() != 0.0
          || control.motionZ() != 0.0
          || control.sprinting(now)) {
        ++ghosts;
      }

      // Verify fresh press immediately works (no lockout)
      now += 10L;
      trace.time = now;
      trace.down(0, 120f, 80f);
      boolean probeDown = control.dispatch(trace);
      if (!probeDown || control.role(0) != TouchLayout.STICK) {
        ++lockouts;
      }
      now += 4L;
      trace.time = now;
      trace.lift(0);
      boolean probeUp = control.dispatch(trace);
      trace.finish();
      if (!probeUp || control.activeMask() != 0L) {
        ++ghosts;
      }
    }

    long[] used = Arrays.copyOf(timings, timingCount);
    Arrays.sort(used);
    long p50 = used.length > 0 ? used[(used.length * 50 - 1) / 100] : 0L;
    long p95 = used.length > 0 ? used[(used.length * 95 - 1) / 100] : 0L;
    long p99 = used.length > 0 ? used[(used.length * 99 - 1) / 100] : 0L;
    long maxNs = used.length > 0 ? used[used.length - 1] : 0L;

    return "{\"op\":\"stress\""
        + ",\"rounds\":" + rounds
        + ",\"frames\":" + timingCount
        + ",\"ghosts\":" + ghosts
        + ",\"lockouts\":" + lockouts
        + ",\"p50Ns\":" + p50
        + ",\"p95Ns\":" + p95
        + ",\"p99Ns\":" + p99
        + ",\"maxNs\":" + maxNs
        + "}";
  }

  private String processLine(String line) {
    Map<String, String> cmd = parseFlatJson(line);
    String op = cmd.get("op");
    if ("init".equals(op)) {
      initController(
          getFloat(cmd, "left"),
          getFloat(cmd, "top"),
          getFloat(cmd, "right"),
          getFloat(cmd, "bottom"));
      return "{\"op\":\"init\""
          + ",\"stickRadius\":" + fmt(layout.stickRadius)
          + ",\"mid\":" + fmt(layout.mid)
          + "}";
    }
    if ("hit".equals(op)) {
      int slot = layout.hit(getFloat(cmd, "x"), getFloat(cmd, "y"));
      return "{\"op\":\"hit\",\"hitRole\":\"" + roleName(slot) + "\",\"slot\":" + slot + "}";
    }
    if ("skill_pos".equals(op)) {
      int slot = getInt(cmd, "slot");
      return "{\"op\":\"skill_pos\",\"slot\":" + slot
          + ",\"x\":" + fmt(layout.x(slot))
          + ",\"y\":" + fmt(layout.y(slot))
          + "}";
    }
    if ("down".equals(op)) {
      int id = getInt(cmd, "id");
      float x = getFloat(cmd, "x");
      float y = getFloat(cmd, "y");
      long t = getLong(cmd, "t");
      trace.time = t;
      trace.down(id, x, y);
      long t0 = System.nanoTime();
      boolean ok = control.dispatch(trace);
      long ns = System.nanoTime() - t0;
      String hitRole = ok ? roleName(control.role(id)) : "none";
      if (!ok) {
        trace.length = 0;
        trace.selected = 0;
      }
      long polledSerial = 0L;
      int polledSlot = -1;
      if (control.poll(polled)) {
        polledSerial = polled.serial;
        polledSlot = polled.slot;
      }
      return formatState("down", ok, hitRole, t, polledSerial, polledSlot, ns);
    }
    if ("move".equals(op)) {
      int id = getInt(cmd, "id");
      float x = getFloat(cmd, "x");
      float y = getFloat(cmd, "y");
      long t = getLong(cmd, "t");
      trace.time = t;
      trace.move(id, x, y);
      trace.moved();
      long t0 = System.nanoTime();
      boolean ok = control.dispatch(trace);
      long ns = System.nanoTime() - t0;
      String hitRole = ok ? roleName(control.role(id)) : "none";
      if (!ok) {
        trace.length = 0;
        trace.selected = 0;
      }
      return formatState("move", ok, hitRole, t, 0L, -1, ns);
    }
    if ("up".equals(op)) {
      int id = getInt(cmd, "id");
      float x = getFloat(cmd, "x");
      float y = getFloat(cmd, "y");
      long t = getLong(cmd, "t");
      trace.time = t;
      trace.move(id, x, y);
      trace.lift(id);
      long t0 = System.nanoTime();
      boolean ok = control.dispatch(trace);
      long ns = System.nanoTime() - t0;
      if (ok) {
        trace.finish();
      } else {
        trace.length = 0;
        trace.selected = 0;
      }
      long polledSerial = 0L;
      int polledSlot = -1;
      if (control.poll(polled)) {
        polledSerial = polled.serial;
        polledSlot = polled.slot;
      }
      return formatState("up", ok, "none", t, polledSerial, polledSlot, ns);
    }
    if ("cancel".equals(op)) {
      long t = getLong(cmd, "t");
      long t0 = System.nanoTime();
      control.cancel();
      long ns = System.nanoTime() - t0;
      trace.length = 0;
      trace.selected = 0;
      return formatState("cancel", true, "none", t, 0L, -1, ns);
    }
    if ("sprinting".equals(op)) {
      long t = getLong(cmd, "t");
      return formatState("sprinting", true, "none", t, 0L, -1, 0L);
    }
    if ("accept".equals(op)) {
      int slot = getInt(cmd, "slot");
      long serial = getLong(cmd, "serial");
      long t = getLong(cmd, "t");
      boolean accepted = control.accept(slot, serial, t);
      return "{\"op\":\"accept\""
          + ",\"accepted\":" + accepted
          + ",\"activeMask\":" + control.activeMask()
          + ",\"lastSerial\":" + control.lastSerial()
          + ",\"motionX\":" + fmt(control.motionX())
          + ",\"motionZ\":" + fmt(control.motionZ())
          + ",\"sprinting\":" + control.sprinting(t)
          + "}";
    }
    if ("stress".equals(op)) {
      int rounds = getInt(cmd, "rounds");
      long seed = getLong(cmd, "seed");
      return runStress(rounds, seed);
    }
    throw new IllegalArgumentException("Unsupported op: " + op);
  }

  public static void main(String[] args) throws IOException {
    TestL175GoldenRunner runner = new TestL175GoldenRunner();
    BufferedReader reader;
    if (args.length >= 1 && !"-".equals(args[0])) {
      reader = new BufferedReader(
          new InputStreamReader(new FileInputStream(args[0]), StandardCharsets.UTF_8));
    } else {
      reader = new BufferedReader(new InputStreamReader(System.in, StandardCharsets.UTF_8));
    }
    try {
      String line;
      while ((line = reader.readLine()) != null) {
        String trimmed = line.trim();
        if (trimmed.isEmpty()) {
          continue;
        }
        System.out.println(runner.processLine(trimmed));
      }
    } finally {
      if (args.length >= 1 && !"-".equals(args[0])) {
        reader.close();
      }
    }
  }
}
