/*
 * 【模块职责】重演器的独立地面采样与动作断言，直接从受验的浮点高度阵列读出四邻点。
 * 【上游入口与下游输出】输入只读地形、实际拖动坐标和发布命令，输出可复算的数值误差和三段式测试路径。
 * 【线程模型与不变量】每个进程单独载入授权地形；投影使用极角与半径，避免照抄生产向量矩阵。
 * 【安全修改指南（供人类与轻量 AI 阅读）】地图高度和三段测试动作属于不同证据。测试动作不是原版职业动作图。
 */
package org.jfzr.touch;

import java.io.IOException;
import java.nio.ByteBuffer;
import java.nio.ByteOrder;
import java.nio.file.Files;
import java.nio.file.Paths;

final class TouchOracle {
  private final float[] heights;
  private final int width;
  private final int height;
  private final double spacing;
  final TouchProjection field;
  private double playerX;
  private double playerZ;
  private double reach;
  double peak;

  TouchOracle(String[] arguments) throws IOException {
    width = Integer.parseInt(arguments[1]);
    height = Integer.parseInt(arguments[2]);
    spacing = Double.parseDouble(arguments[3]);
    byte[] raw = Files.readAllBytes(Paths.get(arguments[0]));
    check(raw.length == width * height * 4, "bad terrain size");
    heights = new float[width * height];
    ByteBuffer.wrap(raw).order(ByteOrder.LITTLE_ENDIAN).asFloatBuffer().get(heights);
    field = new TouchProjection(TouchProjection.grid(width, height, spacing, heights), 0, 0, 1);
  }

  void locate(double u, double v, double range) {
    playerX = u * (width - 1) * spacing;
    playerZ = v * (height - 1) * spacing;
    reach = range;
    field.setPose(playerX, playerZ, reach);
  }

  private double sample(double x, double z) {
    double u = x / spacing;
    double v = z / spacing;
    int ix = (int) u;
    int iz = (int) v;
    double sum = 0;
    for (int row = iz; row <= iz + 1; ++row) {
      for (int col = ix; col <= ix + 1; ++col) {
        double weight = (1 - Math.abs(u - col)) * (1 - Math.abs(v - row));
        sum += heights[col + row * width] * weight;
      }
    }
    return sum;
  }

  void target(TouchController control, TouchTrace input, TouchCommand result) {
    int id = result.pointerId;
    double dx = input.px[id] - control.anchorX(id);
    double depth = control.anchorY(id) - input.py[id];
    double angle = control.yaw() + Math.atan2(dx, depth);
    double pixels = Math.hypot(dx, depth);
    double distance = reach * Math.min(1., pixels / (2 * control.layout().stickRadius));
    double x = playerX + Math.sin(angle) * distance;
    double z = playerZ + Math.cos(angle) * distance;
    double y = sample(x, z);
    double flat = Math.hypot(result.x - x, result.z - z);
    double error = Math.max(Math.abs(result.y - y), Math.max(flat, Math.abs(result.range - distance)));
    check(error < 1.e-10, "ground mismatch");
    peak = Math.max(peak, error);
  }

  static TouchRoutes paths() {
    int[][] ids = new int[TouchLayout.SKILLS][3];
    for (int key = 0; key < ids.length; ++key) {
      for (int phase = 0; phase < 3; ++phase) {
        ids[key][phase] = (key + 1) * 10 + phase;
      }
    }
    return new TouchRoutes(ids, 500);
  }

  static void check(boolean condition, String reason) {
    if (!condition) {
      throw new AssertionError(reason);
    }
  }
}
