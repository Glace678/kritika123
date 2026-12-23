/* 【模块职责】根据可用矩形排布左浮动摇杆、右五颗弧形按键、主键与闪避键。
 * 【上游入口与下游输出】由 View 尺寸、系统安全边和用户改键输入像素坐标，生成不可变的命中与绘制布局。
 * 【线程模型与不变量】构造时一次校验边界和圆盘交叠；每次调整返回新对象，不在按压中改写指针归属。
 * 【安全修改指南（供人类与轻量 AI 阅读）】调整半径和扇弧时，竖屏、横屏、窄边与右侧缺口工况应一起复测。
 */

package org.jfzr.touch;

public final class TouchLayout {
  public static final int SKILLS = 5;
  public static final int CORE = 5;
  public static final int DODGE = 6;
  public static final int STICK = 7;
  public static final int LOOK = 8;
  public static final int PASSIVE = 9;

  public final float left;
  public final float top;
  public final float right;
  public final float bottom;
  public final float mid;
  public final float stickRadius;
  private final float[] cx = new float[STICK];
  private final float[] cy = new float[STICK];
  private final float[] radius = new float[STICK];

  public TouchLayout(float left, float top, float right, float bottom) {
    if (!(left >= 0 && top >= 0 && right <= 65536 && bottom <= 65536)) {
      throw new IllegalArgumentException("invalid safe bounds");
    }
    float dimension = Math.min(bottom - top, (right - left) * .90f);
    if (!(dimension >= 64)) {
      throw new IllegalArgumentException("safe area too small");
    }
    this.left = left;
    this.top = top;
    this.right = right;
    this.bottom = bottom;
    this.mid = (left + right) / 2;
    this.stickRadius = dimension * .115f;
    cx[CORE] = right - dimension * .16f;
    cy[CORE] = bottom - dimension * .17f;
    radius[CORE] = dimension * .093f;
    cx[DODGE] = cx[CORE] - dimension * .166f;
    cy[DODGE] = cy[CORE] - dimension * .018f;
    radius[DODGE] = dimension * .060f;
    for (int i = 0; i < SKILLS; ++i) {
      double angle = Math.PI * (.02 + .14 * i);
      cx[i] = cx[CORE] - dimension * .325f * (float) Math.cos(angle);
      cy[i] = cy[CORE] - dimension * .325f * (float) Math.sin(angle);
      radius[i] = dimension * .056f;
    }
    validate();
  }

  private TouchLayout(TouchLayout saved) {
    left = saved.left;
    top = saved.top;
    right = saved.right;
    bottom = saved.bottom;
    mid = saved.mid;
    stickRadius = saved.stickRadius;
    System.arraycopy(saved.cx, 0, cx, 0, STICK);
    System.arraycopy(saved.cy, 0, cy, 0, STICK);
    System.arraycopy(saved.radius, 0, radius, 0, STICK);
  }

  private void validate() {
    for (int i = 0; i < STICK; ++i) {
      boolean horizontal = cx[i] - radius[i] >= mid && cx[i] + radius[i] <= right;
      boolean vertical = cy[i] - radius[i] >= top && cy[i] + radius[i] <= bottom;
      if (!(horizontal && vertical && radius[i] > 0)) {
        throw new IllegalArgumentException("button outside safe area");
      }
      for (int j = 0; j < i; ++j) {
        if (Math.hypot(cx[i] - cx[j], cy[i] - cy[j]) <= radius[i] + radius[j]) {
          throw new IllegalArgumentException("overlapping buttons");
        }
      }
    }
  }

  public TouchLayout edited(int button, float x, float y, float newRadius) {
    if (button < 0 || button >= STICK || !(newRadius >= .32f * stickRadius)) {
      throw new IllegalArgumentException("invalid button");
    }
    TouchLayout copy = new TouchLayout(this);
    copy.cx[button] = x;
    copy.cy[button] = y;
    copy.radius[button] = newRadius;
    copy.validate();
    return copy;
  }

  public int hit(float x, float y) {
    if (!(x >= left && y >= top && x <= right && y <= bottom)) {
      return PASSIVE;
    }
    if (x < mid) {
      return STICK;
    }
    for (int i = 0; i < STICK; ++i) {
      float dx = x - cx[i];
      float dy = y - cy[i];
      if (dx * dx + dy * dy <= radius[i] * radius[i]) {
        return i;
      }
    }
    return LOOK;
  }

  public float x(int slot) {
    return cx[slot];
  }

  public float y(int slot) {
    return cy[slot];
  }

  public float radius(int slot) {
    return radius[slot];
  }
}
