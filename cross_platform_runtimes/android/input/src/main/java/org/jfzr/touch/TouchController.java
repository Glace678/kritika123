/* 【模块职责】按完整指针快照独立捕获摇杆、视角和各按键，支持同时拖动、释放、打断和重新按下。
 * 【上游入口与下游输出】Android View 或重演器调用 dispatch；宿主从 poll 取命令，读取连续摇杆与视角，显式回送动作接受。
 * 【线程模型与不变量】单 View 线程、无锁、每触点固定槽。触控焦点只在按下时分配，移出热区不丢失，也不抢占。
 * 【安全修改指南（供人类与轻量 AI 阅读）】事件缺失、失焦、取消和无效快照必须清理所有持续状态。不要将队列溢出或越界落点当作提交成功。
 */

package org.jfzr.touch;

import static org.jfzr.touch.TouchLayout.*;

import java.util.Arrays;

public final class TouchController {
  private static final int LIMIT = 32;
  private final TouchRoutes routes;
  private final TouchProjection ground;
  private final int[] owner = new int[PASSIVE];
  private final int[] role = new int[LIMIT];
  private final float[] startX = new float[LIMIT];
  private final float[] startY = new float[LIMIT];
  private final float[] x = new float[LIMIT];
  private final float[] y = new float[LIMIT];
  private final TouchCommand[] queue = new TouchCommand[128];
  private TouchLayout layout;
  private int head;
  private int size;
  private long active;
  private long eventTime = -1;
  private boolean resyncPending;
  private long inputEpoch;
  private long serial;
  private long outer = -1;
  private boolean sprint;
  private double moveX;
  private double moveZ;
  private double yaw;
  private double pitch;
  private int invalidPackets;
  private int dropped;
  private int offGround;

  public TouchController(TouchLayout layout, TouchRoutes paths, TouchProjection projection) {
    if (paths == null || projection == null || layout == null) {
      throw new IllegalArgumentException("layout, approved paths and projection required");
    }
    this.layout = layout;
    this.routes = paths.fresh();
    this.ground = projection;
    for (int i = 0; i < queue.length; ++i) {
      queue[i] = new TouchCommand();
    }
    cancel();
  }

  long inputEpoch() {
    return inputEpoch;
  }

  public void cancel() {
    ++inputEpoch;
    Arrays.fill(owner, -1);
    Arrays.fill(role, -1);
    active = 0;
    eventTime = -1;
    resyncPending = false;
    size = 0;
    head = 0;
    routes.cancel();
    stopMovement();
  }

  public void resize(TouchLayout next) {
    if (next == null) {
      throw new IllegalArgumentException("layout required");
    }
    cancel();
    layout = next;
    resyncPending = true;
  }

  public void camera(double heading, double elevation) {
    if (!(Math.abs(heading) <= 1.e6 && Math.abs(elevation) <= 1.5)) {
      throw new IllegalArgumentException("invalid camera");
    }
    yaw = heading;
    pitch = elevation;
  }

  private boolean validSnapshot(TouchPacket frame) {
    int count = frame.count();
    int index = frame.index();
    if (count < 1 || count > LIMIT || index < 0 || index >= count || frame.timeMillis() < 0) {
      return false;
    }
    long present = 0;
    for (int i = 0; i < count; ++i) {
      int id = frame.id(i);
      if (id < 0 || id >= LIMIT || (present & (1L << id)) != 0) {
        return false;
      }
      if (!(Math.abs(frame.x(i)) <= 1.e6f && Math.abs(frame.y(i)) <= 1.e6f)) {
        return false;
      }
      present |= 1L << id;
    }
    if (frame.timeMillis() < eventTime) {
      return false;
    }
    int action = frame.action();
    if (action == TouchPacket.DOWN) {
      return count == 1;
    }
    if (active == 0) {
      return resyncPending && validResyncAction(action, count);
    }
    if (action == TouchPacket.POINTER_DOWN) {
      return (present ^ active) == (1L << frame.id(index)) && (present & active) == active;
    }
    boolean lift = action == TouchPacket.UP && count == 1;
    boolean partial = action == TouchPacket.POINTER_UP && count > 1;
    return present == active && (lift || partial || action == TouchPacket.MOVE);
  }

  private static boolean validResyncAction(int action, int count) {
    return action == TouchPacket.MOVE
        || (action == TouchPacket.UP && count == 1)
        || ((action == TouchPacket.POINTER_DOWN || action == TouchPacket.POINTER_UP) && count > 1);
  }

  public boolean dispatch(TouchPacket frame) {
    if (frame != null && frame.action() == TouchPacket.CANCEL) {
      cancel();
      return true;
    }
    if (frame == null || !validSnapshot(frame)) {
      ++invalidPackets;
      cancel();
      return false;
    }
    int action = frame.action();
    int selected = frame.id(frame.index());
    if (action == TouchPacket.DOWN) {
      if (active != 0) {
        cancel();
      }
      resyncPending = false;
    }
    if (active == 0 && resyncPending) {
      return resync(frame, action, selected);
    }
    eventTime = frame.timeMillis();
    for (int i = 0; i < frame.count(); ++i) {
      int id = frame.id(i);
      if ((active & (1L << id)) != 0) {
        move(id, frame.x(i), frame.y(i));
      }
    }
    if (action == TouchPacket.DOWN || action == TouchPacket.POINTER_DOWN) {
      return down(selected, frame.x(frame.index()), frame.y(frame.index()));
    }
    if (action == TouchPacket.UP || action == TouchPacket.POINTER_UP) {
      return up(selected);
    }
    return true;
  }

  private boolean resync(TouchPacket frame, int action, int selected) {
    resyncPending = false;
    eventTime = frame.timeMillis();
    int index = frame.index();
    for (int i = 0; i < frame.count(); ++i) {
      if (action == TouchPacket.POINTER_DOWN && i == index) {
        continue;
      }
      rebind(frame.id(i), frame.x(i), frame.y(i));
    }
    if (action == TouchPacket.POINTER_DOWN) {
      return down(selected, frame.x(index), frame.y(index));
    }
    if (action == TouchPacket.UP || action == TouchPacket.POINTER_UP) {
      return up(selected);
    }
    return true;
  }

  private void rebind(int id, float px, float py) {
    int hit = layout.hit(px, py);
    int slot = PASSIVE;
    if ((hit == STICK || hit == LOOK) && owner[hit] == -1) {
      slot = hit;
      owner[slot] = id;
    }
    active |= 1L << id;
    role[id] = slot;
    startX[id] = px;
    startY[id] = py;
    x[id] = px;
    y[id] = py;
  }

  private boolean down(int id, float px, float py) {
    int slot = layout.hit(px, py);
    if (slot != PASSIVE && owner[slot] != -1) {
      slot = PASSIVE;
    }
    if (slot != PASSIVE) {
      owner[slot] = id;
    }
    active |= 1L << id;
    role[id] = slot;
    startX[id] = px;
    startY[id] = py;
    x[id] = px;
    y[id] = py;
    return (slot != CORE && slot != DODGE) || emit(id, slot);
  }

  private void move(int id, float px, float py) {
    if (role[id] == LOOK) {
      double gain = .195 / layout.stickRadius;
      yaw = Math.IEEEremainder(yaw + gain * (px - x[id]), 2 * Math.PI);
      pitch = Math.max(-1.5, Math.min(1.5, pitch - gain * (py - y[id])));
    }
    x[id] = px;
    y[id] = py;
    if (role[id] == STICK) {
      steer((px - startX[id]) / layout.stickRadius, (startY[id] - py) / layout.stickRadius);
    }
  }

  private void steer(double dx, double dz) {
    double magnitude = Math.hypot(dx, dz);
    if (magnitude <= .10) {
      stopMovement();
      return;
    }
    if (magnitude > 1.25) {
      if (outer < 0) {
        outer = eventTime;
      }
      sprint |= eventTime - outer >= 250;
    } else {
      sprint = (sprint || (outer >= 0 && eventTime - outer >= 250)) && magnitude >= .80;
      outer = -1;
    }
    double scale = Math.min(1., (magnitude - .10) / .90) / magnitude;
    moveX = dx * scale;
    moveZ = dz * scale;
  }

  private void stopMovement() {
    outer = -1;
    sprint = false;
    moveX = 0;
    moveZ = 0;
  }

  private boolean up(int id) {
    int slot = role[id];
    boolean accepted = slot >= SKILLS || emit(id, slot);
    if (slot != PASSIVE) {
      owner[slot] = -1;
    }
    if (slot == STICK) {
      stopMovement();
    }
    active &= ~(1L << id);
    role[id] = -1;
    return accepted;
  }

  private boolean target(int id, TouchCommand command) {
    double unit = 2. * layout.stickRadius;
    return ground.target((x[id] - startX[id]) / unit, (startY[id] - y[id]) / unit, yaw, command);
  }

  private boolean emit(int id, int slot) {
    if (size == queue.length || serial == Long.MAX_VALUE) {
      ++dropped;
      return false;
    }
    TouchCommand out = queue[(head + size) % queue.length];
    if (slot < SKILLS && !target(id, out)) {
      ++offGround;
      return false;
    }
    if (slot >= SKILLS) {
      out.x = 0;
      out.y = 0;
      out.z = 0;
      out.range = 0;
    }
    out.pointerId = id;
    out.timeMillis = eventTime;
    out.slot = slot;
    out.phase = slot < SKILLS ? routes.phase(slot, eventTime) : 0;
    out.actionId = slot < SKILLS ? routes.action(slot, eventTime) : 0;
    out.serial = ++serial;
    if (slot < SKILLS) {
      routes.request(slot, serial, eventTime);
    }
    ++size;
    return true;
  }

  public boolean preview(int slot, TouchCommand result) {
    if (slot < 0 || slot >= SKILLS || owner[slot] < 0 || !target(owner[slot], result)) {
      return false;
    }
    result.pointerId = owner[slot];
    result.slot = slot;
    result.timeMillis = eventTime;
    result.serial = 0;
    result.phase = routes.phase(slot, eventTime);
    result.actionId = routes.action(slot, eventTime);
    return true;
  }

  public boolean poll(TouchCommand command) {
    if (size == 0) {
      return false;
    }
    command.copy(queue[head]);
    head = (head + 1) % queue.length;
    --size;
    return true;
  }

  public boolean accept(int slot, long serial, long timeMillis) {
    return routes.accept(slot, serial, timeMillis);
  }

  public int phase(int slot, long now) {
    return routes.phase(slot, now);
  }

  public int action(int slot, long now) {
    return routes.action(slot, now);
  }

  public boolean sprinting(long now) {
    return sprint || (outer >= 0 && now >= outer && now - outer >= 250);
  }

  public int owner(int slot) {
    return owner[slot];
  }

  public int role(int id) {
    return role[id];
  }

  public long activeMask() {
    return active;
  }

  public double motionX() {
    return moveX;
  }

  public double motionZ() {
    return moveZ;
  }

  public double yaw() {
    return yaw;
  }

  public double pitch() {
    return pitch;
  }

  public float anchorX(int id) {
    return startX[id];
  }

  public float anchorY(int id) {
    return startY[id];
  }

  public float currentX(int id) {
    return x[id];
  }

  public float currentY(int id) {
    return y[id];
  }

  public int invalidPackets() {
    return invalidPackets;
  }

  public int dropped() {
    return dropped;
  }

  public int offGround() {
    return offGround;
  }

  public long lastSerial() {
    return serial;
  }

  public TouchLayout layout() {
    return layout;
  }
}
