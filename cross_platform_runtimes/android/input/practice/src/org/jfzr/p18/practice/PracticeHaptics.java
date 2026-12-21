package org.jfzr.p18.practice;

/** 【模块职责】已确认的练习页面可发轻、中、强三类系统触觉提示。
 * 【上下游】定向 WebMessagePort 到本 View 的反馈 API，无脚本可调用的 Java 对象。
 * 【不变量】尊重系统触觉偏好，无振动权限、不持有 Activity 进后台后的端口。
 * 【修改指南】不得用此通道承载游戏输入、网址、文件请求或任意字符串命令。 */
import android.net.Uri;
import android.view.HapticFeedbackConstants;
import android.webkit.WebMessage;
import android.webkit.WebMessagePort;
import android.webkit.WebView;

final class PracticeHaptics {
    private WebMessagePort input;
    void close() {
        if (input != null) input.close();
        input = null;
    }
    void connect(WebView view) {
        close();
        WebMessagePort[] channels = view.createWebMessageChannel();
        input = channels[0];
        input.setWebMessageCallback(new WebMessagePort.WebMessageCallback() {
            @Override public void onMessage(WebMessagePort port, WebMessage message) {
                if (port != input || !PracticeAssets.ENTRY.equals(view.getUrl())) return;
                deliver(view, message.getData());
            }
        });
        WebMessage open = new WebMessage("p18-haptics", new WebMessagePort[]{channels[1]});
        view.postWebMessage(open, Uri.parse(PracticeAssets.ORIGIN));
    }
    private static void deliver(WebView view, String strength) {
        if (!view.hasWindowFocus() || !view.isHapticFeedbackEnabled()) return;
        if ("light".equals(strength)) view.performHapticFeedback(HapticFeedbackConstants.CLOCK_TICK);
        if ("medium".equals(strength)) view.performHapticFeedback(HapticFeedbackConstants.VIRTUAL_KEY);
        if ("strong".equals(strength)) view.performHapticFeedback(HapticFeedbackConstants.LONG_PRESS);
    }
}
