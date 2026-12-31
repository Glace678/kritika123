// 【模块职责】渲染仅限 APP 自带的离线触控练习室。
// 【上游入口与下游输出】系统安全区、前后台、公开能力到唯一 WebView。
// 【线程模型与不变量】不申请网络、录音、文件或覆盖层权限，不连接其他程序。
// 【安全修改指南】平台编译、模拟器和实体设备证据分别核实。
package org.jfzr.p18.practice;

import android.app.Activity;
import android.os.Build;
import android.os.Bundle;
import android.os.SystemClock;
import android.util.Log;
import android.view.DisplayCutout;
import android.view.ViewGroup;
import android.view.ViewParent;
import android.view.WindowInsets;
import android.webkit.WebSettings;
import android.webkit.WebView;

public final class PracticeActivity extends Activity {
  private static final long RECREATE_WINDOW_MS = 5000L;
  private static final int MAX_RECREATES_IN_WINDOW = 3;

  private WebView web;
  private Runnable stopSignals;
  private final PracticeHaptics haptics = new PracticeHaptics();
  private boolean resumed;
  private boolean needsWebRecreate;
  private long recreateWindowStartMs;
  private int recreateCountInWindow;

  @Override
  protected void onCreate(Bundle state) {
    super.onCreate(state);
    attachWebView();
  }

  private void attachWebView() {
    WebView view = new WebView(this);
    WebSettings config = view.getSettings();
    config.setAllowFileAccess(false);
    config.setAllowContentAccess(false);
    config.setJavaScriptCanOpenWindowsAutomatically(false);
    config.setMixedContentMode(WebSettings.MIXED_CONTENT_NEVER_ALLOW);
    config.setDomStorageEnabled(true);
    config.setJavaScriptEnabled(true);
    view.setWebViewClient(new PracticeAssets(getAssets(), haptics, this));
    view.setOnApplyWindowInsetsListener(
        (target, insets) -> {
          applyCutout(insets);
          return insets;
        });
    web = view;
    setContentView(view);
    view.loadUrl(PracticeAssets.ENTRY);
  }

  private void teardownWebView() {
    haptics.close();
    stopSubscriptions();
    if (web == null) {
      return;
    }
    WebView doomed = web;
    web = null;
    doomed.stopLoading();
    doomed.setWebViewClient(null);
    ViewParent parent = doomed.getParent();
    if (parent instanceof ViewGroup) {
      ((ViewGroup) parent).removeView(doomed);
    }
    doomed.removeAllViews();
    doomed.destroy();
  }

  private void stopSubscriptions() {
    if (stopSignals != null) {
      stopSignals.run();
      stopSignals = null;
    }
  }

  private void dispatchBlur() {
    if (web != null && PracticeAssets.ENTRY.equals(web.getUrl())) {
      web.evaluateJavascript("window.dispatchEvent(new Event('blur'))", null);
    }
  }

  private void applyCutout(WindowInsets insets) {
    if (Build.VERSION.SDK_INT < 28 || web == null) {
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

  boolean isResumed() {
    return resumed;
  }

  void handleRenderProcessGone(WebView deadView) {
    if (deadView == null || deadView != web) {
      return;
    }
    teardownWebView();
    if (isFinishing() || isDestroyed()) {
      return;
    }
    if (!resumed) {
      needsWebRecreate = true;
      return;
    }
    if (!allowImmediateRecreate()) {
      Log.e("P18Practice", "Aborted WebView recreate after repeated render process failures");
      return;
    }
    attachWebView();
    web.onResume();
    web.resumeTimers();
    stopSignals = PracticeFacts.subscribe(this, web);
  }

  private boolean allowImmediateRecreate() {
    long now = SystemClock.uptimeMillis();
    if (recreateWindowStartMs == 0L || now - recreateWindowStartMs > RECREATE_WINDOW_MS) {
      recreateWindowStartMs = now;
      recreateCountInWindow = 1;
      return true;
    }
    recreateCountInWindow++;
    return recreateCountInWindow <= MAX_RECREATES_IN_WINDOW;
  }

  @Override
  public void onWindowFocusChanged(boolean hasFocus) {
    super.onWindowFocusChanged(hasFocus);
    if (!hasFocus) {
      dispatchBlur();
    }
  }

  @Override
  protected void onPause() {
    resumed = false;
    dispatchBlur();
    stopSubscriptions();
    haptics.close();
    if (web != null) {
      web.onPause();
      web.pauseTimers();
    }
    super.onPause();
  }

  @Override
  protected void onResume() {
    super.onResume();
    resumed = true;
    if (needsWebRecreate || web == null) {
      needsWebRecreate = false;
      attachWebView();
    }
    web.onResume();
    web.resumeTimers();
    stopSubscriptions();
    stopSignals = PracticeFacts.subscribe(this, web);
    PracticeFacts.deliver(web);
    if (PracticeAssets.ENTRY.equals(web.getUrl())) {
      haptics.connect(web);
    }
  }

  @Override
  public void onTrimMemory(int level) {
    super.onTrimMemory(level);
    if (level >= TRIM_MEMORY_RUNNING_LOW && web != null) {
      web.clearCache(false);
    }
  }

  @Override
  public void onLowMemory() {
    super.onLowMemory();
    if (web != null) {
      web.clearCache(false);
    }
  }

  @Override
  protected void onDestroy() {
    resumed = false;
    teardownWebView();
    super.onDestroy();
  }
}
