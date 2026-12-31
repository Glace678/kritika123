// 【模块职责】从当前自有页面接收轻中强三种可选触觉。
// 【上游入口与下游输出】定向 WebMessagePort 到系统反馈，不暴露 Java 对象。
// 【线程模型与不变量】尊重系统开关，后台关闭端口，不申请振动权限。
// 【安全修改指南】严禁扩展为任意命令、文件访问或跨应用输入。
package org.jfzr.p18.practice;

import android.net.Uri;
import android.os.SystemClock;
import android.util.Log;
import android.view.HapticFeedbackConstants;
import android.webkit.WebMessage;
import android.webkit.WebMessagePort;
import android.webkit.WebView;

final class PracticeHaptics {
  private static final long MIN_INTERVAL_MS = 20L;
  private WebMessagePort input;
  private long lastDeliveredAtMs;

  void close() {
    if (input != null) {
      try {
        input.close();
      } catch (IllegalStateException error) {
        Log.w("P18Practice", "Cannot close haptics message port", error);
      } finally {
        input = null;
      }
    }
    lastDeliveredAtMs = 0L;
  }

  void connect(WebView view) {
    close();
    if (view == null) {
      return;
    }
    try {
      WebMessagePort[] channels = view.createWebMessageChannel();
      input = channels[0];
      input.setWebMessageCallback(
          new WebMessagePort.WebMessageCallback() {
            @Override
            public void onMessage(WebMessagePort port, WebMessage message) {
              if (port != input || message == null || !PracticeAssets.ENTRY.equals(view.getUrl())) {
                return;
              }
              deliver(view, message.getData());
            }
          });
      WebMessage open = new WebMessage("p18-haptics", new WebMessagePort[] {channels[1]});
      view.postWebMessage(open, Uri.parse(PracticeAssets.ORIGIN));
    } catch (IllegalStateException error) {
      Log.w("P18Practice", "Cannot connect haptics message port", error);
      close();
    }
  }

  private void deliver(WebView view, String strength) {
    if (!view.hasWindowFocus() || !view.isHapticFeedbackEnabled()) {
      return;
    }
    int feedback = feedbackConstant(strength);
    if (feedback < 0) {
      return;
    }
    long now = SystemClock.uptimeMillis();
    if (lastDeliveredAtMs != 0L && now - lastDeliveredAtMs < MIN_INTERVAL_MS) {
      return;
    }
    lastDeliveredAtMs = now;
    view.performHapticFeedback(feedback);
  }

  private static int feedbackConstant(String strength) {
    if ("light".equals(strength)) {
      return HapticFeedbackConstants.CLOCK_TICK;
    }
    if ("medium".equals(strength)) {
      return HapticFeedbackConstants.VIRTUAL_KEY;
    }
    if ("strong".equals(strength)) {
      return HapticFeedbackConstants.LONG_PRESS;
    }
    return -1;
  }
}
