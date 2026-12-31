// 【模块职责】只响应 APK 自带的固定练习页面资源。
// 【上游入口与下游输出】只准登记页面通过 AssetManager，其他请求不回退到网络。
// 【线程模型与不变量】拒绝非 GET、任意主机、查询、片段及文件系统 URL。
// 【安全修改指南】新增资源时同时修改两端及工坊打包清单。
package org.jfzr.p18.practice;

import android.content.res.AssetManager;
import android.net.Uri;
import android.os.Build;
import android.util.Log;
import android.webkit.RenderProcessGoneDetail;
import android.webkit.WebResourceRequest;
import android.webkit.WebResourceResponse;
import android.webkit.WebView;
import android.webkit.WebViewClient;
import java.io.ByteArrayInputStream;
import java.io.IOException;
import java.io.InputStream;
import java.util.Collections;

final class PracticeAssets extends WebViewClient {
  static final String ORIGIN = "https://p18.invalid";
  static final String ENTRY = ORIGIN + "/index.html";
  private final AssetManager assets;
  private final PracticeHaptics haptics;
  private final PracticeActivity host;

  PracticeAssets(AssetManager assets, PracticeHaptics haptics, PracticeActivity host) {
    this.assets = assets;
    this.haptics = haptics;
    this.host = host;
  }

  private static String type(String path) {
    switch (path) {
      case "/index.html":
        return "text/html";
      case "/style.css":
        return "text/css";
      case "/layout.js":
      case "/gestures.js":
      case "/paint.js":
      case "/practice.js":
      case "/tier-data.js":
      case "/host.js":
        return "application/javascript";
      default:
        return null;
    }
  }

  private static WebResourceResponse denied(int status) {
    InputStream empty = new ByteArrayInputStream(new byte[0]);
    return new WebResourceResponse(
        "text/plain", "UTF-8", status, "Unavailable", Collections.emptyMap(), empty);
  }

  @Override
  public WebResourceResponse shouldInterceptRequest(WebView view, WebResourceRequest req) {
    if (!"GET".equals(req.getMethod())) {
      return denied(405);
    }
    Uri uri = req.getUrl();
    String path = uri.getEncodedPath();
    if (path == null || !uri.toString().equals(ORIGIN + path)) {
      return denied(403);
    }
    String mime = type(path);
    if (mime == null) {
      return denied(404);
    }
    try {
      InputStream stream = assets.open("touch_practice/" + path.substring(1));
      return new WebResourceResponse(mime, "UTF-8", stream);
    } catch (IOException error) {
      android.util.Log.e("P18Practice", "Bundled practice asset unavailable", error);
      return denied(404);
    }
  }

  @Override
  public boolean shouldOverrideUrlLoading(WebView view, String url) {
    return true;
  }

  @Override
  public boolean shouldOverrideUrlLoading(WebView view, WebResourceRequest request) {
    return true;
  }

  @Override
  public void onPageFinished(WebView view, String url) {
    if (host.isResumed() && ENTRY.equals(url) && ENTRY.equals(view.getUrl())) {
      haptics.connect(view);
      PracticeFacts.deliver(view);
    }
  }

  @Override
  public boolean onRenderProcessGone(WebView view, RenderProcessGoneDetail detail) {
    boolean crashed = Build.VERSION.SDK_INT >= 26 && Api26.didCrash(detail);
    if (crashed) {
      Log.w("P18Practice", "WebView render process crashed; recovering host view");
    } else {
      Log.w("P18Practice", "WebView render process reclaimed by system; recovering host view");
    }
    host.handleRenderProcessGone(view);
    return true;
  }

  private static final class Api26 {
    static boolean didCrash(RenderProcessGoneDetail detail) {
      return detail != null && detail.didCrash();
    }
  }
}
