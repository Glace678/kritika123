/* 【模块职责】定向回归验证闪避高优抢占通道与派生路由固定容量在途序号环形窗。
 * 【上游入口与下游输出】直接驱动 TouchController、DuelPad 与 TouchRoutes，断言同帧抢占、满队防丢、连按不覆写与过期作废。
 * 【线程模型与不变量】纯离线单线程测试；不依赖 Android 运行时，保持零外部状态副作用。
 * 【安全修改指南（供人类与轻量 AI 阅读）】仅覆盖本地队列抢占与在途序号窗口契约，真机延迟与职业动作图另行验证。
 */

package org.jfzr.touch;

import static org.jfzr.touch.TouchLayout.CORE;
import static org.jfzr.touch.TouchLayout.DODGE;
import static org.jfzr.touch.TouchOracle.check;

public final class TestL175DodgeAndRoute {
  private final TouchLayout layout = new TouchLayout(8, 15, 1200, 690);
  private final TouchProjection ground = new TouchProjection(
      TouchProjection.grid(2, 2, 1., new float[4]), 0., 0., 1.);

  private TouchController newController() {
    return new TouchController(layout, TouchOracle.paths(), ground);
  }

  private void tapButton(TouchController control, TouchTrace input, int pointerId, int slot) {
    input.down(pointerId, layout.x(slot), layout.y(slot));
    check(control.dispatch(input), "button down rejected for slot " + slot);
    input.lift(pointerId);
    check(control.dispatch(input), "button up rejected for slot " + slot);
    input.finish();
  }

  private void scenarioASameFramePreemption() {
    TouchController control = newController();
    TouchTrace input = new TouchTrace();
    TouchCommand first = new TouchCommand();
    TouchCommand second = new TouchCommand();
    input.time = 1000;
    input.down(1, layout.x(CORE), layout.y(CORE));
    check(control.dispatch(input), "core down rejected");
    input.down(2, layout.x(DODGE), layout.y(DODGE));
    check(control.dispatch(input), "dodge down rejected");
    check(control.poll(first) && first.slot == DODGE, "expected DODGE(6) first, got " + first.slot);
    check(control.poll(second) && second.slot == CORE, "expected CORE(5) second, got " + second.slot);
    check(!control.poll(first), "unexpected extra command");

    control.cancel();
    input.length = 0;
    input.time = 1100;
    DuelPad pad = new DuelPad(control);
    input.down(3, layout.x(CORE), layout.y(CORE));
    check(control.dispatch(input), "duel core down rejected");
    input.down(4, layout.x(DODGE), layout.y(DODGE));
    check(control.dispatch(input), "duel dodge down rejected");
    int word1 = pad.sample(20, 10);
    check(((word1 >>> 4) & 3) == 2 && pad.current(first) && first.slot == DODGE, "DuelPad did not prioritize DODGE");
    int word2 = pad.sample(20, 10);
    check(((word2 >>> 4) & 3) == 1 && pad.current(second) && second.slot == CORE, "DuelPad lost queued CORE");
  }

  private void scenarioBFullQueueSurvivalAndDoubleDodge() {
    TouchController control = newController();
    TouchTrace input = new TouchTrace();
    TouchCommand out = new TouchCommand();
    input.time = 2000;
    for (int n = 0; n < 128; ++n) {
      tapButton(control, input, 10, CORE);
    }
    check(control.dropped() == 0, "unexpected drop before queue full");
    input.down(11, layout.x(DODGE), layout.y(DODGE));
    check(control.dispatch(input), "DODGE rejected when normal queue full");
    input.lift(11);
    check(control.dispatch(input), "DODGE up rejected");
    input.finish();
    check(control.dropped() == 0, "DODGE counted as dropped on first preemption");

    check(control.poll(out) && out.slot == DODGE, "DODGE did not preempt full queue");
    for (int n = 0; n < 128; ++n) {
      check(control.poll(out) && out.slot == CORE, "queued CORE lost at " + n);
    }
    check(!control.poll(out), "queue not drained");

    // 同一 tick 内连按两次闪避：覆写为最新一次并递增 dropped，且 cancel() 清空未消费闪避。
    tapButton(control, input, 12, DODGE);
    long firstDodgeSerial = control.lastSerial();
    tapButton(control, input, 12, DODGE);
    long secondDodgeSerial = control.lastSerial();
    check(control.dropped() == 1, "double DODGE overwrite did not increment dropped");
    check(control.poll(out) && out.slot == DODGE && out.serial == secondDodgeSerial
        && secondDodgeSerial > firstDodgeSerial, "expected latest DODGE serial");
    check(!control.poll(out), "stale DODGE remained");

    tapButton(control, input, 12, DODGE);
    control.cancel();
    check(!control.poll(out), "cancel did not clear pending DODGE");
  }

  private void scenarioCRapidPressNoOverwrite() {
    TouchController control = newController();
    TouchTrace input = new TouchTrace();
    TouchCommand c1 = new TouchCommand();
    TouchCommand c2 = new TouchCommand();
    input.time = 3000;
    tapButton(control, input, 5, 0);
    input.time = 3005;
    tapButton(control, input, 5, 0);
    check(control.poll(c1) && c1.slot == 0 && c1.phase == 0, "missing c1");
    check(control.poll(c2) && c2.slot == 0 && c2.phase == 0 && c2.serial > c1.serial, "missing c2");

    check(control.accept(0, c1.serial, 3010), "c1 accept failed after rapid c2 press");
    check(control.phase(0, 3010) == 1, "phase did not advance to 1");
    check(!control.accept(0, c1.serial, 3011), "duplicate c1 accept succeeded");
    check(!control.accept(1, c2.serial, 3011), "cross-slot c2 accept succeeded");

    control.cancel();
    check(!control.accept(0, c2.serial, 3012), "c2 accepted after cancel");

    // 确认较新序号时，同槽更早未确认的残留序号一并清空，不可重复推进。
    input.time = 4000;
    tapButton(control, input, 6, 0);
    input.time = 4005;
    tapButton(control, input, 6, 0);
    check(control.poll(c1) && control.poll(c2), "missing rapid pair for newer-first check");
    check(control.accept(0, c2.serial, 4010) && control.phase(0, 4010) == 1, "newer c2 accept failed");
    check(!control.accept(0, c1.serial, 4011), "older c1 was not cleared after c2 accept");
  }

  private void scenarioDExpiredNegativeControl() {
    TouchRoutes paths = TouchOracle.paths();
    paths.request(0, 501, 5000);
    paths.request(0, 502, 5010);
    check(!paths.accept(0, 501, 5501), "expired inflight serial 501 accepted");
    check(!paths.accept(0, 501, 5200), "expired inflight serial 501 revived by earlier timestamp");
    check(paths.phase(0, 5200) == 0, "expired inflight serial advanced phase");
    check(!paths.accept(0, 502, 5009), "backward timestamp accepted");
    check(paths.accept(0, 502, 5510) && paths.phase(0, 5510) == 1, "valid boundary serial 502 rejected");
  }

  public static void main(String[] args) {
    TestL175DodgeAndRoute suite = new TestL175DodgeAndRoute();
    suite.scenarioASameFramePreemption();
    suite.scenarioBFullQueueSurvivalAndDoubleDodge();
    suite.scenarioCRapidPressNoOverwrite();
    suite.scenarioDExpiredNegativeControl();
    System.out.println("TestL175DodgeAndRoute: ALL 4 SCENARIOS PASSED");
  }
}
