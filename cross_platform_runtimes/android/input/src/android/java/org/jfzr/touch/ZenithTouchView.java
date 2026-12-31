/* 【模块职责】自有 Android 视图的真实事件入口，捕获历史移动、指针变化、系统取消、焦点和安全边界变化。
 * 【上游入口与下游输出】宿主通过 attach 置于自有 ViewGroup 顶层；在同一个 UI 线程消费 controller 中的动作和连续状态。
 * 【线程模型与不变量】不缓存 MotionEvent，不读其它应用输入。窗口隐藏、旋转、失焦和拆卸均取消；绘制与命中共用布局。
 * 【安全修改指南（供人类与轻量 AI 阅读）】改 Android 接口后用真实平台 android.jar 编译，并在最低 API 和当前设备上测多点、异形屏、马达。
 */

package org.jfzr.touch;

import android.annotation.SuppressLint;
import android.content.Context;
import android.graphics.Canvas;
import android.graphics.Paint;
import android.os.Build;
import android.os.SystemClock;
import android.view.HapticFeedbackConstants;
import android.view.MotionEvent;
import android.view.View;
import android.view.ViewGroup;
import android.view.WindowInsets;

import static org.jfzr.touch.TouchLayout.*;

public final class ZenithTouchView extends View {
  private final TouchController controller;
  private final Packet packet = new Packet();
  private final Paint ink = new Paint(Paint.ANTI_ALIAS_FLAG);
  private final TouchCommand preview = new TouchCommand();
  private final String[] legends = {"1", "2", "3", "4", "5", "●", "↗"};
  private final float[] editRelX = new float[STICK];
  private final float[] editRelY = new float[STICK];
  private final float[] editRelR = new float[STICK];
  private int editedMask;
  private int insetLeft;
  private int insetTop;
  private int insetRight;
  private int insetBottom;
  private boolean ready;
  private boolean feedback = true;

  private ZenithTouchView(Context context, TouchController controller) {
    super(context);
    this.controller = controller;
    setClickable(true);
    setFocusable(true);
    ink.setTextAlign(Paint.Align.CENTER);
  }

  public static ZenithTouchView attach(ViewGroup parent, TouchRoutes routes, TouchProjection ground) {
    TouchLayout initial = new TouchLayout(0, 0, 256, 256);
    TouchController controller = new TouchController(initial, routes, ground);
    ZenithTouchView overlay = new ZenithTouchView(parent.getContext(), controller);
    parent.addView(overlay, new ViewGroup.LayoutParams(-1, -1));
    overlay.requestApplyInsets();
    return overlay;
  }

  public TouchController controller() {
    return controller;
  }

  public void setFeedback(boolean enabled) {
    feedback = enabled;
  }

  public void edit(int slot, float x, float y, float radius) {
    if (!ready) {
      throw new IllegalStateException("no safe display area");
    }
    TouchLayout current = controller.layout();
    TouchLayout updated = current.edited(slot, x, y, radius);
    recordEdit(current, slot, x, y, radius);
    controller.resize(updated);
    invalidate();
  }

  private void recordEdit(TouchLayout layout, int slot, float x, float y, float radius) {
    float width = layout.right - layout.left;
    float height = layout.bottom - layout.top;
    float dimension = Math.min(height, width * .90f);
    editRelX[slot] = (x - layout.left) / width;
    editRelY[slot] = (y - layout.top) / height;
    editRelR[slot] = radius / dimension;
    editedMask |= 1 << slot;
  }

  private TouchLayout rebuildLayout(float left, float top, float right, float bottom) {
    TouchLayout rebuilt = new TouchLayout(left, top, right, bottom);
    if (editedMask == 0) {
      return rebuilt;
    }
    float width = right - left;
    float height = bottom - top;
    float dimension = Math.min(height, width * .90f);
    for (int slot = 0; slot < STICK; ++slot) {
      if ((editedMask & (1 << slot)) == 0) {
        continue;
      }
      rebuilt = applySavedEdit(rebuilt, slot, left, top, width, height, dimension);
    }
    return rebuilt;
  }

  private TouchLayout applySavedEdit(
      TouchLayout target,
      int slot,
      float left,
      float top,
      float width,
      float height,
      float dimension) {
    float x = left + editRelX[slot] * width;
    float y = top + editRelY[slot] * height;
    float radius = editRelR[slot] * dimension;
    try {
      return target.edited(slot, x, y, radius);
    } catch (IllegalArgumentException ignored) {
      return target;
    }
  }

  public void pause() {
    controller.cancel();
    invalidate();
  }

  private void updateBounds() {
    int right = getWidth() - insetRight;
    int bottom = getHeight() - insetBottom;
    boolean nextReady = Math.min((right - insetLeft) * .90f, bottom - insetTop) >= 64.f;
    TouchLayout current = controller.layout();
    if (nextReady == ready
        && (!nextReady
            || (current.left == insetLeft
                && current.top == insetTop
                && current.right == right
                && current.bottom == bottom))) {
      return;
    }
    ready = nextReady;
    if (ready) {
      controller.resize(rebuildLayout(insetLeft, insetTop, right, bottom));
    } else {
      controller.cancel();
    }
    invalidate();
  }

  @Override
  public WindowInsets onApplyWindowInsets(WindowInsets insets) {
    int left = insets.getSystemWindowInsetLeft();
    int top = insets.getSystemWindowInsetTop();
    int right = insets.getSystemWindowInsetRight();
    int bottom = insets.getSystemWindowInsetBottom();
    if (Build.VERSION.SDK_INT >= 28 && insets.getDisplayCutout() != null) {
      left = Math.max(left, insets.getDisplayCutout().getSafeInsetLeft());
      top = Math.max(top, insets.getDisplayCutout().getSafeInsetTop());
      right = Math.max(right, insets.getDisplayCutout().getSafeInsetRight());
      bottom = Math.max(bottom, insets.getDisplayCutout().getSafeInsetBottom());
    }
    if (left != insetLeft || top != insetTop || right != insetRight || bottom != insetBottom) {
      insetLeft = left;
      insetTop = top;
      insetRight = right;
      insetBottom = bottom;
      updateBounds();
    }
    return insets;
  }

  @Override
  protected void onSizeChanged(int width, int height, int previousWidth, int previousHeight) {
    super.onSizeChanged(width, height, previousWidth, previousHeight);
    updateBounds();
  }

  @Override
  public void onWindowFocusChanged(boolean focused) {
    super.onWindowFocusChanged(focused);
    if (!focused) {
      pause();
    }
  }

  @Override
  protected void onVisibilityChanged(View changedView, int visibility) {
    super.onVisibilityChanged(changedView, visibility);
    if (controller != null && visibility != VISIBLE) {
      pause();
    }
  }

  @Override
  public void setEnabled(boolean enabled) {
    super.setEnabled(enabled);
    if (!enabled && controller != null) {
      pause();
    }
  }

  @Override
  protected void onWindowVisibilityChanged(int visibility) {
    super.onWindowVisibilityChanged(visibility);
    if (controller != null && visibility != VISIBLE) {
      pause();
    }
  }

  @Override
  protected void onDetachedFromWindow() {
    pause();
    super.onDetachedFromWindow();
  }

  static boolean isTouchAction(int action) {
    return action == MotionEvent.ACTION_DOWN
        || action == MotionEvent.ACTION_UP
        || action == MotionEvent.ACTION_MOVE
        || action == MotionEvent.ACTION_CANCEL
        || action == MotionEvent.ACTION_POINTER_DOWN
        || action == MotionEvent.ACTION_POINTER_UP;
  }

  @SuppressLint("ClickableViewAccessibility")
  @Override
  public boolean onTouchEvent(MotionEvent event) {
    if (event == null) {
      return false;
    }
    int action = event.getActionMasked();
    if (!isTouchAction(action)) {
      return false;
    }
    if (!ready || !isEnabled()) {
      pause();
      return false;
    }
    long before = controller.lastSerial();
    packet.event = event;
    try {
      if (action == MotionEvent.ACTION_MOVE) {
        for (int i = 0; i < event.getHistorySize(); ++i) {
          packet.history = i;
          if (!controller.dispatch(packet)) {
            return true;
          }
        }
      }
      packet.history = -1;
      controller.dispatch(packet);
    } finally {
      packet.event = null;
      packet.history = -1;
      postInvalidateOnAnimation();
    }
    if (feedback && controller.lastSerial() != before) {
      performHapticFeedback(HapticFeedbackConstants.VIRTUAL_KEY);
    }
    return true;
  }

  private void disk(Canvas canvas, float x, float y, float radius, int color) {
    ink.setColor(color);
    canvas.drawCircle(x, y, radius, ink);
  }

  private void drawStick(Canvas canvas, TouchLayout layout, long time) {
    int id = controller.owner(STICK);
    if (id < 0) {
      return;
    }
    float x = controller.anchorX(id);
    float y = controller.anchorY(id);
    float radius = layout.stickRadius;
    int glow = controller.sprinting(time) ? 0x9974edc6 : 0x66132636;
    disk(canvas, x, y, radius * 1.25f, glow);
    disk(canvas, x, y, radius, 0x99446376);
    float dx = (float) controller.motionX() * radius;
    float dy = (float) -controller.motionZ() * radius;
    disk(canvas, x + dx, y + dy, radius * .34f, 0xeef7fafb);
  }

  private void drawButton(Canvas canvas, TouchLayout layout, int slot, long time) {
    float x = layout.x(slot);
    float y = layout.y(slot);
    float radius = layout.radius(slot);
    int id = controller.owner(slot);
    int phase = slot < SKILLS ? controller.phase(slot, time) : 0;
    int accent = phase > 0 ? 0xddffbb6b : 0xaa73dcd8;
    disk(canvas, x, y, radius, accent);
    disk(canvas, x, y, radius * .9f, id >= 0 ? 0xdd296785 : 0xbb122639);
    ink.setColor(0xfff9fafa);
    ink.setTextSize(radius * .8f);
    canvas.drawText(legends[slot], x, y + radius * .24f, ink);
    for (int i = 0; i <= phase; ++i) {
      disk(canvas, x + (i - .5f * phase) * radius * .24f, y + radius * .59f, radius * .07f, accent);
    }
    if (id >= 0 && slot < SKILLS) {
      boolean valid = controller.preview(slot, preview);
      float px = controller.currentX(id);
      float py = controller.currentY(id);
      ink.setColor(valid ? 0xff76f4db : 0xffff776a);
      ink.setStrokeWidth(Math.max(1.f, radius * .08f));
      canvas.drawLine(controller.anchorX(id), controller.anchorY(id), px, py, ink);
      disk(canvas, px, py, radius * .15f, ink.getColor());
    }
  }

  @Override
  protected void onDraw(Canvas canvas) {
    super.onDraw(canvas);
    if (!ready) {
      return;
    }
    TouchLayout layout = controller.layout();
    long time = SystemClock.uptimeMillis();
    drawStick(canvas, layout, time);
    boolean animating = controller.activeMask() != 0;
    for (int slot = 0; slot < STICK; ++slot) {
      drawButton(canvas, layout, slot, time);
      animating |= slot < SKILLS && controller.phase(slot, time) != 0;
    }
    if (animating) {
      postInvalidateOnAnimation();
    }
  }

  private static final class Packet implements TouchPacket {
    MotionEvent event;
    int history = -1;

    public long timeMillis() {
      return history < 0 ? event.getEventTime() : event.getHistoricalEventTime(history);
    }

    public int action() {
      return event.getActionMasked();
    }

    public int index() {
      return event.getActionIndex();
    }

    public int count() {
      return event.getPointerCount();
    }

    public int id(int position) {
      return event.getPointerId(position);
    }

    public float x(int position) {
      return history < 0 ? event.getX(position) : event.getHistoricalX(position, history);
    }

    public float y(int position) {
      return history < 0 ? event.getY(position) : event.getHistoricalY(position, history);
    }
  }
}
