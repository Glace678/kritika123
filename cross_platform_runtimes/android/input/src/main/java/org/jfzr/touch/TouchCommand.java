/*
 * 【模块职责】一次本地指令，包含输入联系人、按键、动作路径位置、释放时间和地面目标。
 * 【上游入口与下游输出】调用者预分配命令供 poll 写入；地面目标按米计，仅滑动技能命令有效。
 * 【线程模型与不变量】以 serial 而非指针编号去重；指针抬起后平台可立即把同一个编号分给另一只手指。
 * 【安全修改指南（供人类与轻量 AI 阅读）】需分辨提交请求与已批准动作。只在确认同一 serial 后通知 TouchController.accept。
 */
package org.jfzr.touch;

public final class TouchCommand {
  public long serial;
  public long timeMillis;
  public int pointerId;
  public int slot;
  public int phase;
  public int actionId;
  public double x;
  public double y;
  public double z;
  public double range;

  void copy(TouchCommand source) {
    serial = source.serial;
    timeMillis = source.timeMillis;
    pointerId = source.pointerId;
    slot = source.slot;
    phase = source.phase;
    actionId = source.actionId;
    x = source.x;
    y = source.y;
    z = source.z;
    range = source.range;
  }
}
