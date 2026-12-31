/* 【模块职责】在五个按键上维护经上游允许的单至三段派生路径，每次明确接受才开放下一段。
 * 【上游入口与下游输出】调用者提供已核定、顺序固定的动作编号和衔接窗口；控制器只提交请求，不判断技能是否可用。
 * 【线程模型与不变量】同一输入线程处理接受回执。旧回执、重复回执、超时回执和不同按键的回执不能推进当前路径。
 * 【安全修改指南（供人类与轻量 AI 阅读）】不可将演示动作编号当作职业定义；真实接线时由职业动作图构造并筛选这五条路径。
 */

package org.jfzr.touch;

import java.util.Arrays;

public final class TouchRoutes {
  private static final int INFLIGHT = 4;
  private final int[][] actions = new int[TouchLayout.SKILLS][];
  private final int[] phase = new int[TouchLayout.SKILLS];
  private final int[][] requested = new int[TouchLayout.SKILLS][INFLIGHT];
  private final long[][] sequence = new long[TouchLayout.SKILLS][INFLIGHT];
  private final long[][] issued = new long[TouchLayout.SKILLS][INFLIGHT];
  private final int[] cursor = new int[TouchLayout.SKILLS];
  private final long[] until = new long[TouchLayout.SKILLS];
  private final int windowMillis;

  public TouchRoutes(int[][] approvedPaths, int windowMillis) {
    boolean valid = approvedPaths != null && approvedPaths.length == actions.length;
    if (!valid || windowMillis < 1 || windowMillis > 5000) {
      throw new IllegalArgumentException("invalid route table");
    }
    this.windowMillis = windowMillis;
    for (int slot = 0; slot < actions.length; ++slot) {
      actions[slot] = validatedPath(approvedPaths[slot]);
    }
  }

  private static int[] validatedPath(int[] source) {
    if (source == null || source.length < 1 || source.length > 3) {
      throw new IllegalArgumentException("path must contain one to three actions");
    }
    int[] path = source.clone();
    for (int index = 0; index < path.length; index++) {
      if (path[index] < 1) {
        throw new IllegalArgumentException("expected a positive action id");
      }
      for (int prior = 0; prior < index; prior++) {
        if (path[index] == path[prior]) {
          throw new IllegalArgumentException("cyclic action path");
        }
      }
    }
    return path;
  }

  TouchRoutes fresh() {
    return new TouchRoutes(actions, windowMillis);
  }

  int phase(int slot, long time) {
    return time < until[slot] ? phase[slot] : 0;
  }

  int action(int slot, long time) {
    return actions[slot][phase(slot, time)];
  }

  void request(int slot, long serial, long time) {
    int index = cursor[slot];
    sequence[slot][index] = serial;
    requested[slot][index] = phase(slot, time);
    issued[slot][index] = time;
    cursor[slot] = (index + 1) % INFLIGHT;
  }

  boolean accept(int slot, long serial, long time) {
    if (slot < 0 || slot >= actions.length || serial <= 0) {
      return false;
    }
    long[] slotSeq = sequence[slot];
    int match = -1;
    for (int k = 0; k < INFLIGHT; ++k) {
      if (slotSeq[k] == serial) {
        match = k;
        break;
      }
    }
    if (match < 0 || time < issued[slot][match]) {
      return false;
    }
    if (time - issued[slot][match] > windowMillis || time > Long.MAX_VALUE - windowMillis) {
      slotSeq[match] = 0;
      return false;
    }
    for (int i = 0; i < INFLIGHT; ++i) {
      if (slotSeq[i] <= serial) {
        slotSeq[i] = 0;
      }
    }
    phase[slot] = (requested[slot][match] + 1) % actions[slot].length;
    until[slot] = time + windowMillis;
    return true;
  }

  void cancel() {
    for (int i = 0; i < actions.length; ++i) {
      until[i] = 0;
      cursor[i] = 0;
      Arrays.fill(sequence[i], 0);
    }
  }
}
