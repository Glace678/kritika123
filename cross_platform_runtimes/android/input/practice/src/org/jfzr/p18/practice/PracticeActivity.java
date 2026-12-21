package org.jfzr.p18.practice;

/** 【模块职责】渲染 APP 自带的离线触控练习室，不启动、修改或控制其他程序。
 * 【上下游】系统安全区和前后台信号到唯一 WebView；不申请网络、录音、文件或覆盖层权限。
 * 【不变量】使用正常系统 WebView；不忽略 TLS 错误，不接受外部页面或任意导航。
 * 【修改指南】适配新增平台时保留硬件/模拟器/交叉构建证据区分。 */
import android.app.Activity;
import android.os.Build;
import android.os.Bundle;
import android.view.DisplayCutout;
import android.view.WindowInsets;
import android.webkit.WebSettings;
import android.webkit.WebView;

public final class PracticeActivity extends Activity {
    private WebView web;
    private final PracticeHaptics haptics = new PracticeHaptics();
    @Override protected void onCreate(Bundle state) {
        super.onCreate(state);
        web = new WebView(this);
        WebSettings config = web.getSettings();
        config.setAllowFileAccess(false);
        config.setAllowContentAccess(false);
        config.setJavaScriptCanOpenWindowsAutomatically(false);
        config.setMixedContentMode(WebSettings.MIXED_CONTENT_NEVER_ALLOW);
        config.setDomStorageEnabled(true);
        config.setJavaScriptEnabled(true);
        web.setWebViewClient(new PracticeAssets(getAssets(), haptics));
        web.setOnApplyWindowInsetsListener((view, insets) -> {
            applyCutout(insets);
            return insets;
        });
        setContentView(web);
        web.loadUrl(PracticeAssets.ENTRY);
    }
    private void applyCutout(WindowInsets insets) {
        if (Build.VERSION.SDK_INT < 28) return;
        DisplayCutout cutout = insets.getDisplayCutout();
        if (cutout == null) { web.setPadding(0, 0, 0, 0); return; }
        web.setPadding(cutout.getSafeInsetLeft(), cutout.getSafeInsetTop(),
                cutout.getSafeInsetRight(), cutout.getSafeInsetBottom());
    }
    @Override protected void onPause() {
        if (PracticeAssets.ENTRY.equals(web.getUrl())) {
            web.evaluateJavascript("window.dispatchEvent(new Event('blur'))", null);
        }
        haptics.close();
        web.onPause();
        super.onPause();
    }
    @Override protected void onResume() {
        super.onResume();
        web.onResume();
        if (PracticeAssets.ENTRY.equals(web.getUrl())) haptics.connect(web);
    }
    @Override protected void onDestroy() {
        haptics.close();
        web.destroy();
        super.onDestroy();
    }
}
