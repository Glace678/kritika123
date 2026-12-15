/*
 * 【模块职责】按真实事件快照语义生成可重排的指针输入，供触摸控制器和练习时间轴共同重演。
 * 【上游入口与下游输出】测试按稳定编号设置坐标和动作，再将同一帧以不同索引顺序递交给两份状态机。
 * 【线程模型与不变量】测试事件不借用 Android 对象；保留每个坐标值，重排后同步修正 actionIndex。
 * 【安全修改指南（供人类与轻量 AI 阅读）】每次抬手先发快照再移除编号。严禁以伪造 Android 实机事件回执代替系统测试。
 */
package org.jfzr.touch;

import java.util.Random;

final class TouchTrace implements TouchPacket {
  final float[] px = new float[32];
  final float[] py = new float[32];
  final int[] ids = new int[32];
  int length;
  int code;
  int selected;
  long time;

  void move(int id, float x, float y) {
    px[id] = x;
    py[id] = y;
  }

  void down(int id, float x, float y) {
    move(id, x, y);
    code = length == 0 ? DOWN : POINTER_DOWN;
    selected = length;
    ids[length++] = id;
  }

  void lift(int id) {
    code = length == 1 ? UP : POINTER_UP;
    for (int i = 0; i < length; ++i) {
      if (ids[i] == id) {
        selected = i;
        return;
      }
    }
    throw new AssertionError("untracked pointer");
  }

  void moved() {
    code = MOVE;
    selected = 0;
  }

  void finish() {
    if (code == UP || code == POINTER_UP) {
      ids[selected] = ids[--length];
    } else if (code == CANCEL) {
      length = 0;
    }
    selected = 0;
  }

  void shuffle(Random random) {
    int keep = ids[selected];
    for (int i = length - 1; i > 0; --i) {
      int j = random.nextInt(i + 1);
      int swap = ids[i];
      ids[i] = ids[j];
      ids[j] = swap;
    }
    for (int i = 0; i < length; ++i) {
      if (ids[i] == keep) {
        selected = i;
      }
    }
  }

  long mask() {
    long result = 0;
    for (int i = 0; i < length; ++i) {
      result |= 1L << ids[i];
    }
    return result;
  }

  public long timeMillis() {
    return time;
  }

  public int action() {
    return code;
  }

  public int index() {
    return selected;
  }

  public int count() {
    return length;
  }

  public int id(int index) {
    return ids[index];
  }

  public float x(int index) {
    return px[ids[index]];
  }

  public float y(int index) {
    return py[ids[index]];
  }
}
