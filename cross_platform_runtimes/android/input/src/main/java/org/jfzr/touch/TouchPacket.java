/*
 * 【模块职责】定义 Android MotionEvent 与本地重演共用的、无平台对象逃逸的触摸帧接口。
 * 【上游入口与下游输出】适配器提供当前动作及快照；同帧按索引读取，跨帧只能按 pointerId 关联。
 * 【线程模型与不变量】仅派发期间有效，不保存平台 MotionEvent。毫秒使用 Android uptime 时钟。
 * 【安全修改指南（供人类与轻量 AI 阅读）】旧坐标历史按时间排序先发 MOVE；抬手帧仍含即将离开的指针。
 */
package org.jfzr.touch;

public interface TouchPacket {
  int DOWN = 0;
  int UP = 1;
  int MOVE = 2;
  int CANCEL = 3;
  int POINTER_DOWN = 5;
  int POINTER_UP = 6;

  long timeMillis();
  int action();
  int index();
  int count();
  int id(int position);
  float x(int position);
  float y(int position);
}
