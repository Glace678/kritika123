/*
 * 【模块职责】用获准地形建立与视口相机相同对角线的连续三角采样，输出每格两次原始高度以供跨端复核。
 * 【上游入口与下游输出】读取指定的只读高度文件和网格元数据，写出全格内部两点的双精度结果。
 * 【线程模型与不变量】单线程独立采样；保留旧双线性接口的对照，角点、负坐标和非等距格均显式验证。
 * 【安全修改指南（供人类与轻量 AI 阅读）】不可把高度一致性解释为角色能站立、原生碰撞或设备触摸。
 */
package org.jfzr.touch;

import static org.jfzr.touch.TouchOracle.check;

import java.io.IOException;
import java.nio.ByteBuffer;
import java.nio.ByteOrder;
import java.nio.file.Files;
import java.nio.file.Path;
import java.nio.file.StandardOpenOption;

public final class TouchMesh {
  private static void controls() {
    float[] heights = {0, 1, 2, 4};
    TouchProjection.Height old = TouchProjection.grid(2, 2, 1, heights);
    TouchProjection.Height next = TouchProjection.triangularGrid(2, 2, 2, 3, heights);
    heights[1] = 1000;
    check(old.at(.5, .5) == 1.75, "legacy bilinear drift");
    check(next.at(1, 1.5) == 1.5, "wrong diagonal");
    check(next.at(2, 3) == 4 && next.at(2, 0) == 1, "boundary or alias");
    check(next.at(1.5, 2.25) == 2.75, "right triangle");
    check(Double.isNaN(next.at(0, -1)) && Double.isNaN(next.at(4, 3)), "outside terrain");
    check(Double.isNaN(next.at(Double.NaN, 0)), "NaN address");
  }

  public static void main(String[] args) throws IOException {
    controls();
    int width = Integer.parseInt(args[1]);
    int height = Integer.parseInt(args[2]);
    double step = Double.parseDouble(args[3]);
    byte[] bytes = Files.readAllBytes(Path.of(args[0]));
    check(bytes.length == width * height * 4, "source length");
    float[] heights = new float[width * height];
    ByteBuffer.wrap(bytes).order(ByteOrder.LITTLE_ENDIAN).asFloatBuffer().get(heights);
    TouchProjection.Height terrain = TouchProjection.triangularGrid(width, height, step, step, heights);
    int cells = (width - 1) * (height - 1);
    ByteBuffer values = ByteBuffer.allocate(cells * 16).order(ByteOrder.LITTLE_ENDIAN);
    for (int v = 0; v < height - 1; ++v) {
      for (int u = 0; u < width - 1; ++u) {
        values.putDouble(terrain.at((u + .25) * step, (v + .125) * step));
        values.putDouble(terrain.at((u + .75) * step, (v + .875) * step));
      }
    }
    Files.write(Path.of(args[4]), values.array(), StandardOpenOption.CREATE_NEW);
  }
}
