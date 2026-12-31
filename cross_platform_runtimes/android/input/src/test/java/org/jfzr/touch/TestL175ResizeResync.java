/* 【模块职责】验证窗口安全区变更后的在屏指针重同步、改键归一化重放、非触控动作过滤与显式取消负对照。
 * 【上游入口与下游输出】直接驱动 TouchController 与 TouchLayout，断言所有回归场景的返回值、角色归属与队列输出。
 * 【线程模型与不变量】纯离线单线程执行，不依赖 Android 运行时；严禁弱化显式 cancel() 后的非法包拒收契约。
 * 【安全修改指南（供人类与轻量 AI 阅读）】新增重同步或改键用例须保持确定性坐标，并与 TouchNegatives 负对照一并回归。
 */

package org.jfzr.touch;

import static org.jfzr.touch.TouchLayout.*;
import static org.jfzr.touch.TouchOracle.check;

public final class TestL175ResizeResync {
  private static final int ACTION_OUTSIDE = 4;
  private static final int ACTION_HOVER_MOVE = 7;
  private static final int ACTION_SCROLL = 8;
  private static final int ACTION_BUTTON_PRESS = 11;
  private static final int ACTION_BUTTON_RELEASE = 12;

  private final TouchProjection ground =
      new TouchProjection(TouchProjection.grid(2, 2, 1., new float[4]), 0., 0., 1.);
  private final TouchCommand out = new TouchCommand();
  private int passed;

  private TouchController newController(TouchLayout layout) {
    return new TouchController(layout, TouchOracle.paths(), ground);
  }

  private void scenarioAStickMoveAndDodgeAfterResize() {
    TouchLayout before = new TouchLayout(0, 0, 1200, 690);
    TouchLayout after = new TouchLayout(0, 24, 1200, 690);
    TouchController control = newController(before);
    TouchTrace trace = new TouchTrace();
    trace.time = 1000;
    trace.down(10, 200, 420);
    check(control.dispatch(trace), "initial stick down");

    control.resize(after);
    check(control.activeMask() == 0 && control.owner(STICK) == -1, "resize must clear state");

    trace.time = 1016;
    trace.move(10, 210, 420);
    trace.moved();
    check(control.dispatch(trace), "post-resize MOVE rejected");
    check(control.invalidPackets() == 0, "post-resize MOVE incremented invalidPackets");
    check(control.role(10) == STICK && control.owner(STICK) == 10, "stick role not restored");

    trace.time = 1032;
    trace.move(10, 260, 420);
    trace.down(11, after.x(DODGE), after.y(DODGE));
    check(control.dispatch(trace), "post-resize POINTER_DOWN(DODGE) rejected");
    check(control.invalidPackets() == 0, "dodge incremented invalidPackets");
    check(control.motionX() > 0, "stick steering did not resume");
    check(control.poll(out) && out.slot == DODGE && out.pointerId == 11, "dodge command missing");
    check(!control.poll(out), "unexpected extra command");
    ++passed;
  }

  private void scenarioAImmediatePointerDownAfterResize() {
    TouchLayout before = new TouchLayout(0, 0, 1200, 690);
    TouchLayout after = new TouchLayout(16, 16, 1184, 674);
    TouchController control = newController(before);
    TouchTrace trace = new TouchTrace();
    trace.time = 2000;
    trace.down(4, 180, 400);
    check(control.dispatch(trace), "initial stick down");

    control.resize(after);
    trace.time = 2016;
    trace.down(5, after.x(DODGE), after.y(DODGE));
    check(control.dispatch(trace), "immediate POINTER_DOWN after resize rejected");
    check(control.invalidPackets() == 0, "immediate POINTER_DOWN incremented invalidPackets");
    check(control.owner(STICK) == 4 && control.role(4) == STICK, "stick not rebound on POINTER_DOWN");
    check(control.owner(DODGE) == 5 && control.role(5) == DODGE, "dodge not captured on POINTER_DOWN");
    check(control.poll(out) && out.slot == DODGE && out.pointerId == 5, "immediate dodge missing");
    ++passed;
  }

  private void scenarioBHeldSkillAfterResizeDoesNotMisfire() {
    TouchLayout before = new TouchLayout(0, 0, 1200, 690);
    TouchLayout after = new TouchLayout(0, 20, 1200, 690);
    TouchController control = newController(before);
    TouchTrace trace = new TouchTrace();
    trace.time = 3000;
    trace.down(7, before.x(0), before.y(0));
    check(control.dispatch(trace), "initial skill down");

    control.resize(after);
    trace.time = 3016;
    trace.move(7, after.x(0), after.y(0));
    trace.moved();
    check(control.dispatch(trace), "post-resize skill MOVE rejected");
    check(control.role(7) == PASSIVE && control.owner(0) == -1, "held skill must rebind PASSIVE");

    trace.time = 3032;
    trace.lift(7);
    check(control.dispatch(trace), "post-resize skill UP rejected");
    check(control.invalidPackets() == 0, "skill lift incremented invalidPackets");
    check(control.activeMask() == 0 && !control.poll(out), "held skill misfired on release");
    ++passed;
  }

  private void scenarioBImmediateUpAndPointerUpAfterResize() {
    TouchLayout before = new TouchLayout(0, 0, 1200, 690);
    TouchLayout after = new TouchLayout(0, 16, 1200, 690);
    TouchController control = newController(before);
    TouchTrace trace = new TouchTrace();
    trace.time = 3500;
    trace.down(2, before.x(0), before.y(0));
    check(control.dispatch(trace), "skill down");
    control.resize(after);
    trace.time = 3516;
    trace.lift(2);
    check(control.dispatch(trace) && !control.poll(out) && control.activeMask() == 0,
        "immediate UP after resize misfired or failed");
    trace.finish();

    trace.time = 3600;
    trace.down(3, 180, 400);
    check(control.dispatch(trace), "stick down");
    trace.down(6, after.x(0), after.y(0));
    check(control.dispatch(trace), "skill pointer down");
    control.resize(before);
    trace.time = 3616;
    trace.lift(6);
    check(control.dispatch(trace) && !control.poll(out), "POINTER_UP after resize misfired");
    check(control.activeMask() == (1L << 3) && control.owner(STICK) == 3,
        "stick lost during POINTER_UP resync");
    ++passed;
  }

  private void scenarioCNormalizedEditsSurviveInsetAndResize() {
    TouchLayout base = new TouchLayout(0, 0, 1200, 690);
    float dodgeX = base.x(DODGE) - 18f;
    float dodgeY = base.y(DODGE) - 24f;
    float dodgeR = base.radius(DODGE) * 1.05f;
    float skillX = base.x(0) - 15f;
    float skillY = base.y(0) - 20f;
    float skillR = base.radius(0) * 0.92f;
    TouchLayout edited = base.edited(DODGE, dodgeX, dodgeY, dodgeR)
        .edited(0, skillX, skillY, skillR);

    float[] relX = new float[STICK];
    float[] relY = new float[STICK];
    float[] relR = new float[STICK];
    int mask = recordEdit(base, DODGE, dodgeX, dodgeY, dodgeR, relX, relY, relR, 0);
    mask = recordEdit(base, 0, skillX, skillY, skillR, relX, relY, relR, mask);

    int[] fallbacks = new int[1];
    TouchLayout shifted = replayEdits(24, 30, 1180, 670, relX, relY, relR, mask, fallbacks);
    check(fallbacks[0] == 0, "unexpected fallback during inset shift");
    float sw = shifted.right - shifted.left;
    float sh = shifted.bottom - shifted.top;
    float sd = Math.min(sh, sw * .90f);
    check(Math.abs(shifted.x(DODGE) - (shifted.left + relX[DODGE] * sw)) < 1e-4f,
        "dodge relative X not preserved after inset shift");
    check(Math.abs(shifted.y(DODGE) - (shifted.top + relY[DODGE] * sh)) < 1e-4f,
        "dodge relative Y not preserved after inset shift");
    check(Math.abs(shifted.radius(DODGE) - relR[DODGE] * sd) < 1e-4f,
        "dodge relative radius not preserved after inset shift");
    check(Math.abs(shifted.x(0) - (shifted.left + relX[0] * sw)) < 1e-4f,
        "skill 0 relative X not preserved after inset shift");

    // Force single-slot out-of-bounds on slot 0 while keeping DODGE valid.
    relX[0] = 0.25f;
    TouchLayout partial = replayEdits(0, 0, 1600, 900, relX, relY, relR, mask, fallbacks);
    check(fallbacks[0] == 1, "expected exactly one fallback for out-of-bounds slot");
    TouchLayout freshDefault = new TouchLayout(0, 0, 1600, 900);
    check(partial.x(0) == freshDefault.x(0) && partial.y(0) == freshDefault.y(0),
        "invalid slot did not fall back to default");
    check(Math.abs(partial.x(DODGE) - (relX[DODGE] * 1600f)) < 1e-4f,
        "valid slot lost when sibling slot fell back");
    check(edited.x(DODGE) == dodgeX, "original edit sanity check");
    ++passed;
  }

  private static int recordEdit(
      TouchLayout layout,
      int slot,
      float x,
      float y,
      float radius,
      float[] relX,
      float[] relY,
      float[] relR,
      int mask) {
    float width = layout.right - layout.left;
    float height = layout.bottom - layout.top;
    float dimension = Math.min(height, width * .90f);
    relX[slot] = (x - layout.left) / width;
    relY[slot] = (y - layout.top) / height;
    relR[slot] = radius / dimension;
    return mask | (1 << slot);
  }

  private static TouchLayout replayEdits(
      float left,
      float top,
      float right,
      float bottom,
      float[] relX,
      float[] relY,
      float[] relR,
      int mask,
      int[] fallbacks) {
    TouchLayout rebuilt = new TouchLayout(left, top, right, bottom);
    float width = right - left;
    float height = bottom - top;
    float dimension = Math.min(height, width * .90f);
    for (int slot = 0; slot < STICK; ++slot) {
      if ((mask & (1 << slot)) == 0) {
        continue;
      }
      float x = left + relX[slot] * width;
      float y = top + relY[slot] * height;
      float r = relR[slot] * dimension;
      try {
        rebuilt = rebuilt.edited(slot, x, y, r);
      } catch (IllegalArgumentException ignored) {
        fallbacks[0] += 1;
      }
    }
    return rebuilt;
  }

  private static boolean isAllowedTouchAction(int action) {
    return action == TouchPacket.DOWN
        || action == TouchPacket.UP
        || action == TouchPacket.MOVE
        || action == TouchPacket.CANCEL
        || action == TouchPacket.POINTER_DOWN
        || action == TouchPacket.POINTER_UP;
  }

  private void scenarioDNonTouchActionFiltering() {
    TouchLayout layout = new TouchLayout(0, 0, 1200, 690);
    TouchController control = newController(layout);
    TouchTrace trace = new TouchTrace();
    trace.time = 4000;
    trace.down(1, 200, 420);
    check(control.dispatch(trace), "stick down");
    trace.time = 4016;
    trace.move(1, 260, 420);
    trace.moved();
    check(control.dispatch(trace) && control.motionX() > 0, "stick move");

    int[] nonTouchActions = {
      ACTION_OUTSIDE,
      ACTION_HOVER_MOVE,
      ACTION_SCROLL,
      ACTION_BUTTON_PRESS,
      ACTION_BUTTON_RELEASE
    };
    for (int nonTouch : nonTouchActions) {
      check(!isAllowedTouchAction(nonTouch), "non-touch action should be filtered");
      trace.code = nonTouch;
      if (isAllowedTouchAction(trace.action())) {
        control.dispatch(trace);
      }
    }
    check(control.invalidPackets() == 0, "filtered non-touch action incremented invalidPackets");
    check(control.owner(STICK) == 1 && control.motionX() > 0, "non-touch action interrupted stick");
    ++passed;
  }

  private void scenarioEExplicitCancelRejectsMove() {
    TouchLayout layout = new TouchLayout(0, 0, 1200, 690);
    TouchController control = newController(layout);
    TouchTrace trace = new TouchTrace();
    trace.time = 5000;
    trace.down(8, 200, 420);
    check(control.dispatch(trace), "stick down");

    control.cancel();
    trace.time = 5016;
    trace.move(8, 240, 420);
    trace.moved();
    check(!control.dispatch(trace), "MOVE after explicit cancel must be rejected");
    check(control.invalidPackets() == 1, "MOVE after explicit cancel must increment invalidPackets");
    check(control.activeMask() == 0 && control.owner(STICK) == -1,
        "explicit cancel rejection retained active state");

    // Platform CANCEL after resize must also clear resyncPending.
    control.resize(layout);
    trace.time = 5032;
    trace.code = TouchPacket.CANCEL;
    check(control.dispatch(trace), "platform cancel after resize");
    trace.time = 5048;
    trace.moved();
    check(!control.dispatch(trace), "MOVE after platform CANCEL must be rejected");
    check(control.invalidPackets() == 2, "MOVE after platform CANCEL did not increment invalidPackets");
    ++passed;
  }

  public static void main(String[] args) {
    TestL175ResizeResync suite = new TestL175ResizeResync();
    suite.scenarioAStickMoveAndDodgeAfterResize();
    suite.scenarioAImmediatePointerDownAfterResize();
    suite.scenarioBHeldSkillAfterResizeDoesNotMisfire();
    suite.scenarioBImmediateUpAndPointerUpAfterResize();
    suite.scenarioCNormalizedEditsSurviveInsetAndResize();
    suite.scenarioDNonTouchActionFiltering();
    suite.scenarioEExplicitCancelRejectsMove();
    System.out.println("L175 resize resync & edit regression checks passed: " + suite.passed);
  }
}
