/* 【模块职责】验证不完整指针包、重复编号、抢焦点、队列边界、地形越界与迟到回执的可观测拒绝。
 * 【上游入口与下游输出】重演前主动破坏各项前提，验证每个拒绝路径和清理后的状态。
 * 【线程模型与不变量】全部在测试线程进行；合法取消不计入异常事件，不能保留未消费的按键。
 * 【安全修改指南（供人类与轻量 AI 阅读）】负对照若不再生效，必须先查语义变更，不可把损坏样本混入正常五指统计。
 */

package org.jfzr.touch;

import static org.jfzr.touch.TouchLayout.*;
import static org.jfzr.touch.TouchOracle.check;

final class TouchNegatives {
  private final TouchLayout layout = new TouchLayout(8, 15, 1200, 690);
  private final TouchController control;
  private final TouchTrace input = new TouchTrace();
  private final TouchCommand out = new TouchCommand();
  private int checks;

  TouchNegatives(TouchProjection field) {
    control = new TouchController(layout, TouchOracle.paths(), field);
  }

  private void begin() {
    input.length = 0;
    control.cancel();
    input.time = 900;
    input.down(31, 150, 150);
    check(control.dispatch(input), "setup down");
    input.down(0, layout.x(0), layout.y(0));
    check(control.dispatch(input), "setup extra down");
    input.moved();
  }

  private void reject() {
    int before = control.invalidPackets();
    check(!control.dispatch(input), "invalid snapshot accepted");
    check(control.invalidPackets() == before + 1, "missing invalid count");
    check(control.activeMask() == 0 && control.owner(STICK) == -1, "retained invalid stream");
    check(!control.poll(out), "invalid frame emitted");
    ++checks;
  }

  private void malformed() {
    begin();
    input.ids[1] = 31;
    reject();
    begin();
    input.ids[0] = 32;
    reject();
    begin();
    input.ids[1] = -1;
    reject();
    begin();
    input.px[31] = Float.NaN;
    reject();
    begin();
    input.py[0] = Float.POSITIVE_INFINITY;
    reject();
    begin();
    --input.time;
    reject();
    begin();
    input.length = 1;
    reject();
    begin();
    input.selected = 2;
    reject();
    begin();
    input.code = TouchPacket.UP;
    reject();
    begin();
    input.code = TouchPacket.POINTER_DOWN;
    reject();
  }

  private void collision() {
    begin();
    input.down(3, layout.x(0), layout.y(0));
    check(control.dispatch(input) && control.owner(0) == 0 && control.role(3) == PASSIVE, "capture stolen");
    input.lift(3);
    check(control.dispatch(input) && control.owner(0) == 0 && !control.poll(out), "passive up fired");
    input.finish();
    input.lift(0);
    check(control.dispatch(input) && control.poll(out), "lost actual owner");
    check(!control.accept(1, out.serial, input.time), "ack crossed buttons");
    check(!control.accept(0, out.serial, input.time + 501), "late ack accepted");
    control.cancel();
    check(!control.accept(0, out.serial, input.time), "cancelled ack accepted");
    checks += 5;
  }

  private void capacity() {
    control.cancel();
    input.length = 0;
    for (int n = 0; n < 129; ++n) {
      input.down(26, layout.x(CORE), layout.y(CORE));
      check(control.dispatch(input) == (n < 128), "queue boundary mismatch");
      input.lift(26);
      check(control.dispatch(input), "release after overflow");
      input.finish();
    }
    check(control.dropped() == 1, "overflow hidden");
    long last = 0;
    for (int n = 0; n < 128; ++n) {
      check(control.poll(out) && out.serial > last, "queue reordered");
      last = out.serial;
    }
    check(!control.poll(out), "silent queue expansion");
    ++checks;
  }

  private void borders() {
    TouchProjection tiny = new TouchProjection(TouchProjection.grid(2, 2, 1., new float[4]), 0., 0., 10.);
    TouchController test = new TouchController(layout, TouchOracle.paths(), tiny);
    input.length = 0;
    input.down(26, layout.x(3), layout.y(3));
    check(test.dispatch(input), "edge capture");
    input.move(26, 0, 0);
    input.lift(26);
    check(!test.dispatch(input) && test.offGround() == 1 && test.activeMask() == 0, "off-map target");
    check(!test.poll(out), "off-map command emitted");
    ++checks;
    try {
      layout.edited(1, layout.x(2), layout.y(2), layout.radius(2));
      throw new AssertionError("overlapping layout accepted");
    } catch (IllegalArgumentException expected) {
      ++checks;
    }
    int[][] cyclic = new int[5][3];
    cyclic[0] = new int[] {10, 11, 10};
    try {
      new TouchRoutes(cyclic, 500);
      throw new AssertionError("cyclic path accepted");
    } catch (IllegalArgumentException expected) {
      check(expected.getMessage().contains("cyclic"), "wrong path rejection");
      ++checks;
    }
  }

  private void expiredAcknowledgement() {
    TouchRoutes paths = TouchOracle.paths();
    paths.request(0, 101, 1000);
    check(!paths.accept(0, 101, 1501), "expired receipt accepted");
    check(!paths.accept(0, 101, 1200), "expired receipt revived by older timestamp");
    check(paths.phase(0, 1200) == 0, "expired receipt advanced chain");
    paths.request(0, 102, 1600);
    check(paths.accept(0, 102, 1601) && paths.action(0, 1601) == 11, "fresh receipt not accepted");
    check(!paths.accept(0, 102, 1602), "duplicate receipt advanced chain");
    checks += 5;
  }

  private void backwardFreshGesture() {
    control.cancel();
    input.length = 0;
    input.time = 1000;
    input.down(26, layout.x(CORE), layout.y(CORE));
    check(control.dispatch(input) && control.poll(out), "ordinary first press");
    input.time = 1020;
    input.lift(26);
    check(control.dispatch(input), "ordinary release");
    input.finish();
    input.time = 1019;
    input.down(26, layout.x(CORE), layout.y(CORE));
    reject();
    input.length = 0;
    input.time = 1030;
    input.down(26, layout.x(CORE), layout.y(CORE));
    check(control.dispatch(input) && control.poll(out), "fresh gesture after clear");
    control.cancel();
    input.length = 0;
    checks += 3;
  }

  public static void main(String[] args) {
    TouchProjection field = new TouchProjection(
        TouchProjection.grid(2, 2, 1., new float[4]), 0., 0., 1.);
    TouchNegatives fixture = new TouchNegatives(field);
    if (args.length == 1 && args[0].equals("expiry")) {
      fixture.expiredAcknowledgement();
    } else if (args.length == 1 && args[0].equals("backward")) {
      fixture.backwardFreshGesture();
    } else {
      fixture.run();
    }
    System.out.println("Owned touch chronology checks: " + fixture.checks);
  }

  int run() {
    malformed();
    collision();
    capacity();
    borders();
    expiredAcknowledgement();
    backwardFreshGesture();
    return checks;
  }
}
