// 【模块职责】渲染仅限 APP 自带的离线触控练习室。
// 【上游入口与下游输出】系统安全区、前后台、公开能力到唯一 WebView。
// 【线程模型与不变量】不申请网络、录音、文件或覆盖层权限，不连接其他程序。
// 【安全修改指南】平台编译、模拟器和实体设备证据分别核实。
package org.jfzr.p18.practice;

import android.app.Activity;
import android.os.Build;
import android.os.Bundle;
import android.view.DisplayCutout;
import android.view.WindowInsets;
import android.webkit.WebSettings;
import android.webkit.WebView;

public final class PracticeActivity extends Activity {
  private WebView web;
  private Runnable stopSignals;
  private final PracticeHaptics haptics = new PracticeHaptics();

  @Override
  protected void onCreate(Bundle state) {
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
    web.setOnApplyWindowInsetsListener(
        (view, insets) -> {
          applyCutout(insets);
          return insets;
        });
    setContentView(web);
    web.loadUrl(PracticeAssets.ENTRY);
  }

  private void applyCutout(WindowInsets insets) {
    if (Build.VERSION.SDK_INT < 28) {
      return;
    }
    DisplayCutout cutout = insets.getDisplayCutout();
    if (cutout == null) {
      web.setPadding(0, 0, 0, 0);
      return;
    }
    web.setPadding(
        cutout.getSafeInsetLeft(),
        cutout.getSafeInsetTop(),
        cutout.getSafeInsetRight(),
        cutout.getSafeInsetBottom());
  }

  @Override
  protected void onPause() {
    if (PracticeAssets.ENTRY.equals(web.getUrl())) {
      web.evaluateJavascript("window.dispatchEvent(new Event('blur'))", null);
    }
    if (stopSignals != null) {
      stopSignals.run();
      stopSignals = null;
    }
    haptics.close();
    web.onPause();
    super.onPause();
  }

  @Override
  protected void onResume() {
    super.onResume();
    web.onResume();
    stopSignals = PracticeFacts.subscribe(this, web);
    PracticeFacts.deliver(web);
    if (PracticeAssets.ENTRY.equals(web.getUrl())) {
      haptics.connect(web);
    }
  }

  @Override
  protected void onDestroy() {
    haptics.close();
    web.destroy();
    super.onDestroy();
  }
}
