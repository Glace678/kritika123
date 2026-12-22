/* 【模块职责】以五指混合轨迹量测焦点、摇杆、视角、释放指令、三段派生和同屏乱序回放。
 * 【上游入口与下游输出】输入确定种子、地面预言机和共用计数器；返回单次五指 MOVE 生产派发原始计时。
 * 【线程模型与不变量】按下时单独登记期望角色，不借用生产命中函数；每个包后检查全部编号且和另一指针排列逐项比对。
 * 【安全修改指南（供人类与轻量 AI 阅读）】新增触控行为需加入独立预期断言，不把取消时清掉未消费的请求算作撤销后的有效动作。
 */

package org.jfzr.touch;

import static org.jfzr.touch.TouchLayout.*;
import static org.jfzr.touch.TouchOracle.check;

import java.util.Arrays;
import java.util.Random;

final class TouchTrial {
  final TouchOracle ground;
  final TouchRoutes paths = TouchOracle.paths();
  final TouchTrace frame = new TouchTrace();
  final TouchCommand result = new TouchCommand();
  final TouchCommand copy = new TouchCommand();
  final int[] expected = new int[32];
  final int[] id = new int[32];
  final Random random = new Random();
  TouchController control;
  TouchController replay;
  TouchLayout layout;
  int key;
  int other;
  long cpu;
  int frames;
  int commands;
  int aimed;
  int stages;
  int cancelled;
  int resized;
  int views;
  int repointed;
  long signature = 1;

  TouchTrial(TouchOracle ground) {
    this.ground = ground;
    for (int i = 0; i < id.length; ++i) {
      id[i] = i;
    }
  }

  private void setup(int seed) {
    cpu = -1;
    random.setSeed(seed);
    frame.time = 100;
    frame.length = 0;
    frame.selected = 0;
    Arrays.fill(expected, -1);
    for (int i = 0; i < id.length; ++i) {
      id[i] = i;
    }
    for (int i = 0; i < 5; ++i) {
      int at = i + random.nextInt(id.length - i);
      int swap = id[i];
      id[i] = id[at];
      id[at] = swap;
    }
    key = random.nextInt(SKILLS);
    other = (key + 1 + random.nextInt(SKILLS - 1)) % SKILLS;
    int width = 320 + random.nextInt(2600);
    int height = 360 + random.nextInt(1960);
    layout = new TouchLayout(random.nextInt(45), random.nextInt(60), width - 30, height - 30);
    if (seed % 5 == 0) {
      layout = layout.edited(key, layout.x(key), layout.y(key), layout.radius(key) * .9f);
    }
    ground.locate(.2 + .6 * random.nextDouble(), .2 + .6 * random.nextDouble(), 1 + random.nextDouble() * 13);
    control = new TouchController(layout, paths, ground.field);
    replay = new TouchController(layout, paths, ground.field);
    double yaw = random.nextDouble() * 6 - 3;
    control.camera(yaw, 0);
    replay.camera(yaw, 0);
  }

  private void checkFrame() {
    check(control.activeMask() == frame.mask() && replay.activeMask() == frame.mask(), "active mask");
    for (int i = 0; i < frame.length; ++i) {
      int pointer = frame.ids[i];
      int slot = expected[pointer];
      check(control.role(pointer) == slot && replay.role(pointer) == slot, "role stolen");
      check(control.owner(slot) == pointer && replay.owner(slot) == pointer, "pointer id drift");
      check(control.currentX(pointer) == frame.px[pointer], "x dropped");
      check(control.currentY(pointer) == frame.py[pointer], "y dropped");
    }
    check(control.motionX() == replay.motionX() && control.motionZ() == replay.motionZ(), "movement replay");
    check(control.yaw() == replay.yaw() && control.pitch() == replay.pitch(), "camera replay");
    check(control.sprinting(frame.time) == replay.sprinting(frame.time), "sprint replay");
    check(control.lastSerial() == replay.lastSerial(), "command count replay");
    check(Math.hypot(control.motionX(), control.motionZ()) <= 1.00000000001, "analog overflow");
    signature = signature * 31 + control.activeMask();
    signature = signature * 31 + Double.doubleToLongBits(control.yaw());
    ++frames;
  }

  private void send(boolean measure) {
    long start = measure ? System.nanoTime() : 0;
    boolean accepted = control.dispatch(frame);
    if (measure) {
      cpu = System.nanoTime() - start;
    }
    check(accepted, "valid packet rejected");
    frame.shuffle(random);
    check(replay.dispatch(frame), "reordered valid packet rejected");
    frame.finish();
    checkFrame();
  }

  private void press(int pointer, int slot, float x, float y) {
    ++frame.time;
    expected[pointer] = slot;
    frame.down(pointer, x, y);
    send(false);
  }

  private void button(int pointer, int slot) {
    press(pointer, slot, layout.x(slot), layout.y(slot));
  }

  private void release(int pointer) {
    ++frame.time;
    int slot = expected[pointer];
    expected[pointer] = -1;
    frame.lift(pointer);
    send(false);
    check(control.role(pointer) == -1 && control.owner(slot) == -1, "continued capture after up");
    check(replay.role(pointer) == -1 && replay.owner(slot) == -1, "replay stuck after up");
  }

  private void command(int pointer, int slot, int phase) {
    check(control.poll(result) && replay.poll(copy), "lost command");
    check(result.pointerId == pointer && result.slot == slot && result.phase == phase, "incorrect command");
    check(result.timeMillis == frame.time && result.serial == control.lastSerial(), "command timing");
    check(result.pointerId == copy.pointerId && result.serial == copy.serial && result.slot == copy.slot,
        "command replay");
    check(result.actionId == copy.actionId && result.phase == copy.phase, "command action replay");
    check(result.x == copy.x && result.y == copy.y && result.z == copy.z, "target replay");
    check(!control.poll(copy) && !replay.poll(copy), "double commit");
    if (slot < SKILLS) {
      check(result.actionId == (slot + 1) * 10 + phase, "unapproved branch");
      ground.target(control, frame, result);
      check(control.accept(slot, result.serial, frame.time), "acknowledgement refused");
      check(replay.accept(slot, result.serial, frame.time), "replay acknowledgement refused");
      check(!control.accept(slot, result.serial, frame.time), "duplicate acknowledgement");
      check(control.phase(slot, frame.time) == (phase + 1) % 3, "wrong new stage");
      ++aimed;
    }
    signature = signature * 31 + result.actionId;
    signature = signature * 31 + Double.doubleToLongBits(result.y);
    ++commands;
  }

  private void drag(int pointer) {
    float scale = layout.stickRadius * 6;
    frame.move(pointer, (random.nextFloat() - .5f) * scale + control.anchorX(pointer),
        (random.nextFloat() - .5f) * scale + control.anchorY(pointer));
  }

  private void gesture() {
    float radius = layout.stickRadius;
    float ax = layout.left + .38f * (layout.mid - layout.left);
    float ay = layout.top + .62f * (layout.bottom - layout.top);
    press(id[0], STICK, ax, ay);
    press(id[1], LOOK, layout.mid + .1f * radius, layout.top + radius);
    button(id[2], key);
    button(id[3], other);
    button(id[4], DODGE);
    command(id[4], DODGE, 0);
    check(Long.bitCount(control.activeMask()) == 5, "not five pointers");
    double oldYaw = control.yaw();
    double angle = random.nextDouble() * 6.28;
    float reach = 1.6f * radius;
    frame.move(id[0], ax + reach * (float) Math.cos(angle), ay + reach * (float) Math.sin(angle));
    frame.move(id[1], ax, ay);
    drag(id[2]);
    drag(id[3]);
    drag(id[4]);
    frame.time += 5;
    frame.moved();
    send(true);
    check(oldYaw != control.yaw() && !control.sprinting(frame.time + 249), "premature sprint or dead view");
    check(control.sprinting(frame.time + 250), "sprint failed to latch without new move");
    check(Math.abs(control.motionX() - Math.cos(angle)) < .00001, "bad joystick x");
    check(Math.abs(control.motionZ() + Math.sin(angle)) < .00001, "bad joystick z");
    check(control.preview(key, copy) && copy.serial == 0 && copy.pointerId == id[2], "wrong preview");
    ground.target(control, frame, copy);
    ++views;
    frame.time += 250;
    frame.move(id[0], ax + .9f * radius, ay);
    frame.moved();
    send(false);
    check(control.sprinting(frame.time), "sprint hysteresis");
    release(id[4]);
    button(id[4], CORE);
    command(id[4], CORE, 0);
    ++repointed;
  }

  private void combo() {
    for (int phase = 0; phase < 3; ++phase) {
      if (phase > 0) {
        button(id[2], key);
        drag(id[2]);
        frame.time += 15;
        frame.moved();
        send(false);
      }
      release(id[2]);
      command(id[2], key, phase);
      ++stages;
    }
  }

  private void finish(int seed) {
    if (seed % 10 == 0) {
      frame.code = TouchPacket.CANCEL;
      send(false);
      ++cancelled;
    } else if (seed % 10 == 1) {
      control.cancel();
      replay.cancel();
      frame.length = 0;
      ++cancelled;
    } else if (seed % 10 == 2) {
      control.resize(layout);
      replay.resize(layout);
      frame.length = 0;
      ++resized;
    } else {
      while (frame.length > 0) {
        int pointer = frame.ids[random.nextInt(frame.length)];
        release(pointer);
        if (pointer == id[3]) {
          command(pointer, other, 0);
          check(control.phase(other, frame.time + 500) == 0, "window did not expire");
        }
      }
    }
    for (int slot = 0; slot < PASSIVE; ++slot) {
      check(control.owner(slot) == -1 && replay.owner(slot) == -1, "stuck owner");
    }
    check(control.activeMask() == 0 && replay.activeMask() == 0, "stuck pointer");
    check(!control.poll(copy) && !replay.poll(copy), "latent command");
    check(control.motionX() == 0 && control.motionZ() == 0 && !control.sprinting(frame.time), "stuck stick");
    check(control.dropped() == 0 && control.invalidPackets() == 0 && control.offGround() == 0, "drop counter");
  }

  long run(int seed) {
    setup(seed);
    gesture();
    combo();
    finish(seed);
    // 同一时钟刻度内完成属于有效样本；-1 表示本轮未采集。
    check(cpu >= 0, "missing or negative timer");
    return cpu;
  }
}
