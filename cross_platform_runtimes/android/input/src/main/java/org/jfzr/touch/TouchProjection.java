/*
 * 【模块职责】把屏幕拖动矢量经当前朝向转到世界地面，保留按住时的距离和命中点。
 * 【上游入口与下游输出】宿主给出玩家位置、范围和只读地形高度；超出地形的点返回无效，不能静默使用零高度。
 * 【线程模型与不变量】调用线程独占。闭区间内的角点可采样；每个位置最多访问相邻四个格点。
 * 【安全修改指南（供人类与轻量 AI 阅读）】不要把地面采样当作可通行或可施放证据；合法性由宿主另行核验。
 */
package org.jfzr.touch;

public final class TouchProjection {
  public interface Height {
    double at(double x, double z);
  }

  public static Height grid(final int width, final int height, final double spacing, final float[] values) {
    boolean valid = width >= 2 && height >= 2 && values != null && (long) width * height == values.length;
    if (!valid || !(spacing > 0 && spacing <= 10000)) {
      throw new IllegalArgumentException("invalid height field");
    }
    final float[] samples = values.clone();
    return new Height() {
      @Override
      public double at(double x, double z) {
        double u = x / spacing;
        double v = z / spacing;
        if (!(u >= 0 && u <= width - 1 && v >= 0 && v <= height - 1)) {
          return Double.NaN;
        }
        int column = Math.min((int) u, width - 2);
        int row = Math.min((int) v, height - 2);
        int index = column + row * width;
        double dx = u - column;
        double dz = v - row;
        double first = (1 - dx) * samples[index] + dx * samples[index + 1];
        double second = (1 - dx) * samples[index + width] + dx * samples[index + width + 1];
        return (1 - dz) * first + dz * second;
      }
    };
  }

  private final Height terrain;
  private double x;
  private double z;
  private double maxRange;

  public TouchProjection(Height terrain, double x, double z, double maxRange) {
    if (terrain == null) {
      throw new IllegalArgumentException("ground required");
    }
    this.terrain = terrain;
    setPose(x, z, maxRange);
  }

  public void setPose(double x, double z, double maxRange) {
    if (!(Math.abs(x) <= 1.e6 && Math.abs(z) <= 1.e6 && maxRange > 0 && maxRange <= 10000)) {
      throw new IllegalArgumentException("invalid ground pose");
    }
    this.x = x;
    this.z = z;
    this.maxRange = maxRange;
  }

  boolean target(double dx, double forward, double yaw, TouchCommand out) {
    double fraction = Math.hypot(dx, forward);
    double scale = maxRange / Math.max(1., fraction);
    double cosine = Math.cos(yaw);
    double sine = Math.sin(yaw);
    double tx = x + (dx * cosine + forward * sine) * scale;
    double tz = z + (forward * cosine - dx * sine) * scale;
    double ty = terrain.at(tx, tz);
    if (!(Math.abs(ty) <= 1.e6)) {
      return false;
    }
    out.x = tx;
    out.y = ty;
    out.z = tz;
    out.range = Math.min(1., fraction) * maxRange;
    return true;
  }
}
