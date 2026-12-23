/* 【模块职责】将双方独立的触摸流经正式练习适配器输入 Java 双人房间，保留每帧输入和完整状态用于跨端互验。
 * 【上游入口与下游输出】从私有测试地形读高度，仅用于指令点位。练习核输入字只含方向、按钮和受控延时。
 * 【线程模型与不变量】纯离线单线程；从房间真实事件位接受派生路径，不把请求次数当作执行次数。
 * 【安全修改指南（供人类与轻量 AI 阅读）】目标位置、原生进图、职业动作与角色站立高度不在本重演的判定范围。
 */

package org.jfzr.touch;

import org.jfzr.pvp.arena.DuelTimeline;

import static org.jfzr.touch.TouchLayout.*;
import static org.jfzr.touch.TouchOracle.check;

import java.io.IOException;
import java.nio.ByteBuffer;
import java.nio.ByteOrder;
import java.nio.file.Files;
import java.nio.file.Path;
import java.nio.file.StandardOpenOption;

public final class TouchDuel {
  private static final int TICKS = 1000;
  private final TouchLayout layout = new TouchLayout(20, 18, 1200, 680);
  private final TouchTrace input = new TouchTrace();
  private final TouchCommand request = new TouchCommand();
  private final TouchController control;
  private final DuelPad pad;
  private final int side;
  private int commands;
  private int accepted;
  private int advanced;

  private TouchDuel(int side, TouchOracle geometry) {
    this.side = side;
    control = new TouchController(layout, TouchOracle.paths(), geometry.field);
    pad = new DuelPad(control);
    input.down(29, 185, 420);
    check(control.dispatch(input), "stick not captured");
  }

  private void press(int slot) {
    input.down(16, layout.x(slot), layout.y(slot));
    check(control.dispatch(input), "not captured");
    if (slot < SKILLS) {
      input.move(16, layout.x(slot) + side * 65, layout.y(slot) - 24);
    }
    input.lift(16);
    check(control.dispatch(input), "not released");
    input.finish();
  }

  private int step(int tick) {
    input.time = 1000L * tick / 60;
    int direction = tick % 90 < 70 ? side : 0;
    input.move(29, 185 + direction * 100, 420);
    input.moved();
    check(control.dispatch(input), "analog sample lost");
    int interval = side > 0 ? 15 : 23;
    if (tick % 127 == 0) {
      press(DODGE);
    } else if (tick % interval == 0) {
      press((tick / (interval * 4)) % SKILLS);
    }
    int word = pad.sample(114, 30);
    int buttons = 0;
    if (pad.current(request)) {
      ++commands;
      buttons = request.slot == DODGE ? DuelTimeline.DODGE : DuelTimeline.SKILL;
    }
    check(word == DuelTimeline.input(direction, 0, buttons, 114, 30), "word encoding drift");
    return word;
  }

  private void acknowledge(ByteBuffer state, int start) {
    int events = state.getInt(start + 116);
    if (pad.current(request) && request.slot < SKILLS && (events & 2) != 0) {
      check(control.accept(request.slot, request.serial, input.time), "accepted action not acknowledged");
      ++accepted;
      if (request.phase > 0) {
        ++advanced;
      }
    }
  }

  private static void focusReset() {
    var original = new TouchLayout(20, 18, 1200, 680);
    var edited = original.edited(DODGE, original.x(DODGE), original.y(DODGE), original.radius(DODGE) * .95f);
    var twice = edited.edited(CORE, edited.x(CORE), edited.y(CORE), edited.radius(CORE) * .96f);
    check(edited.radius(DODGE) != original.radius(DODGE) && twice.radius(DODGE) == edited.radius(DODGE),
        "independent layout edits must preserve prior bindings without mutating the original");
    var ground = new TouchProjection((x, z) -> 0, 0, 0, 10);
    var control = new TouchController(original, TouchOracle.paths(), ground);
    var pad = new DuelPad(control);
    var trace = new TouchTrace();
    var readback = new TouchCommand();
    for (int round = 0; round < 3; round++) {
      trace.time += 100;
      trace.down(4, control.layout().x(DODGE), control.layout().y(DODGE));
      check(control.dispatch(trace), "ordinary dodge not captured");
      trace.lift(4);
      check(control.dispatch(trace), "ordinary dodge not released");
      trace.finish();
      check((pad.sample(40, 10) >>> 4 & 3) == 2 && pad.current(readback), "fresh touch lost");
      if (round == 0) {
        control.cancel();
      } else if (round == 1) {
        control.resize(twice);
      } else {
        trace.code = TouchPacket.CANCEL;
        check(control.dispatch(trace), "platform cancel lost");
      }
      readback.serial = -1;
      check(!pad.current(readback) && readback.serial == -1, "stale touch after focus, resize or cancellation");
    }
    System.out.println("TOUCH focus/resize/platform-cancel cleared last command; fresh contacts restored");
  }

  public static void main(String[] args) throws IOException {
    if (args.length == 1 && "--focus-reset".equals(args[0])) {
      focusReset();
      return;
    }
    TouchOracle geometry = new TouchOracle(args);
    geometry.locate(.5, .5, 10);
    TouchDuel first = new TouchDuel(1, geometry);
    TouchDuel second = new TouchDuel(-1, geometry);
    DuelTimeline room = new DuelTimeline(311, 721);
    ByteBuffer words = ByteBuffer.allocate(8 * TICKS).order(ByteOrder.LITTLE_ENDIAN);
    byte[] states = new byte[DuelTimeline.BYTES * TICKS];
    ByteBuffer state = ByteBuffer.wrap(states).order(ByteOrder.LITTLE_ENDIAN);
    for (int tick = 1; tick <= TICKS; ++tick) {
      int offset = (tick - 1) * DuelTimeline.BYTES;
      int left = first.step(tick);
      int right = second.step(tick);
      words.putInt(left).putInt(right);
      check(room.advance(left, right), "advance");
      check(room.snapshot(states, offset) == DuelTimeline.BYTES, "snapshot");
      first.acknowledge(state, offset + 48);
      second.acknowledge(state, offset + 176);
    }
    Files.write(Path.of(args[4]), words.array(), StandardOpenOption.CREATE_NEW);
    Files.write(Path.of(args[5]), states, StandardOpenOption.CREATE_NEW);
    System.out.printf("{\"frames\":%d,\"commands\":%d,\"accepted\":%d,\"advanced\":%d}%n",
        TICKS, first.commands + second.commands, first.accepted + second.accepted,
        first.advanced + second.advanced);
  }
}
