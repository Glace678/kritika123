/* 【模块职责】把本机触控连续轴和单次按钮请求编码为双人练习输入，不连接账户或远端。
 * 【上游入口与下游输出】帧调度器每个六十分之一秒调用一次 sample；如有派生命令，使用返回的请求身份等候宿主确认。
 * 【线程模型与不变量】同一线程先排空动作帧再读下一条；同时提交的命令分帧保留，不把重复按压合并成一个布尔量。
 * 【安全修改指南（供人类与轻量 AI 阅读）】练习核只认方向和两个按钮位，不能把它冒充具体技能、三维目标获准或原生网络协议。
 */

package org.jfzr.touch;

public final class DuelPad {
  private final TouchController controller;
  private final TouchCommand current = new TouchCommand();
  private boolean delivered;
  private long sampledEpoch;

  public DuelPad(TouchController controller) {
    if (controller == null) {
      throw new IllegalArgumentException("input controller required");
    }
    this.controller = controller;
  }

  private static int axis(double value) {
    if (Math.abs(value) < .25) {
      return 0;
    }
    return value > 0 ? 1 : 2;
  }

  public int sample(int rttMillis, int interpolationMillis) {
    if (rttMillis < 0 || rttMillis > 2000 || interpolationMillis < 0 || interpolationMillis > 100) {
      throw new IllegalArgumentException("invalid timing sample");
    }
    double angle = controller.yaw();
    double cosine = Math.cos(angle);
    double sine = Math.sin(angle);
    int x = axis(controller.motionX() * cosine + controller.motionZ() * sine);
    int z = axis(controller.motionZ() * cosine - controller.motionX() * sine);
    delivered = controller.poll(current);
    sampledEpoch = controller.inputEpoch();
    int buttons = 0;
    if (delivered) {
      buttons = current.slot == TouchLayout.DODGE ? 2 : 1;
    }
    return x | (z << 2) | (buttons << 4) | (rttMillis << 8) | (interpolationMillis << 19);
  }

  public boolean current(TouchCommand output) {
    if (!delivered || sampledEpoch != controller.inputEpoch()) {
      return false;
    }
    output.copy(current);
    return true;
  }
}
