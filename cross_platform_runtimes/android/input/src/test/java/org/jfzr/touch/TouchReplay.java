/*
 * 【模块职责】在独立受限 JVM 运行可重现的五指随机轨迹和失败用例，保存每次规定派发耗时。
 * 【上游入口与下游输出】接收高度二进制与格距、原始计时路径、种子上限及可选逐种子记录路径。标准输出仅包含计数和重放签名。
 * 【线程模型与不变量】计时覆盖一次五指 MOVE 的真实状态机派发，不包含生成器、渲染、屏幕扫描或系统排队。
 * 【安全修改指南（供人类与轻量 AI 阅读）】使用新的私有输出路径，边界测试不得当作真实 Android 手指回执。
 */
package org.jfzr.touch;

import java.io.IOException;
import java.nio.ByteBuffer;
import java.nio.ByteOrder;
import java.nio.file.Files;
import java.nio.file.Path;
import java.nio.file.StandardOpenOption;
import java.util.Locale;

public final class TouchReplay {
  private TouchReplay() {
  }

  public static void main(String[] args) throws IOException {
    TouchOracle ground = new TouchOracle(args);
    ground.locate(.5, .5, 10);
    int controls = new TouchNegatives(ground.field).run();
    TouchTrial trial = new TouchTrial(ground);
    int count = Integer.parseInt(args[5]);
    ByteBuffer samples = ByteBuffer.allocate(Math.multiplyExact(8, count)).order(ByteOrder.LITTLE_ENDIAN);
    ByteBuffer trace = null;
    if (args.length == 7) {
      trace = ByteBuffer.allocate(Math.multiplyExact(24, count)).order(ByteOrder.LITTLE_ENDIAN);
    }
    for (int seed = 1; seed <= count; ++seed) {
      try {
        samples.putLong(trial.run(seed));
        if (trace != null) {
          trace.putInt(seed).putInt(trial.frames).putInt(trial.commands).putInt(trial.views);
          trace.putLong(trial.signature);
        }
      } catch (RuntimeException | AssertionError error) {
        throw new AssertionError("touch stream " + seed + ", time " + trial.frame.time, error);
      }
    }
    Files.write(Path.of(args[4]), samples.array(), StandardOpenOption.CREATE_NEW);
    if (trace != null) {
      Files.write(Path.of(args[6]), trace.array(), StandardOpenOption.CREATE_NEW);
    }
    System.out.printf(Locale.ROOT, "{\"pid\":%d,\"streams\":%d,\"frames\":%d,\"commands\":%d,",
        ProcessHandle.current().pid(), count, trial.frames, trial.commands);
    System.out.printf(Locale.ROOT, "\"previews\":%d,\"aimed\":%d,\"stages\":%d,\"repurposed\":%d,",
        trial.views, trial.aimed, trial.stages, trial.repointed);
    System.out.printf(Locale.ROOT, "\"cancelled\":%d,\"resized\":%d,\"controls\":%d,\"max_error\":%.17g,",
        trial.cancelled, trial.resized, controls, ground.peak);
    System.out.printf(Locale.ROOT, "\"signature\":\"%016x\"}%n", trial.signature);
  }
}
