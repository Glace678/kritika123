package org.jfzr.p18.practice;

/** 【模块职责】只向练习室内的固定 HTTPS 资源名返回 APK 中对应的六个文件。
 * 【上下游】WebView 请求到本地 AssetManager；不回退到网络或任意路径。
 * 【不变量】不接受查询、片段、非 GET、额外主机或文件系统 URL。
 * 【修改指南】如新增资源，同步固定表、共享页面和打包清单。 */
import android.content.res.AssetManager;
import android.net.Uri;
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

    PracticeAssets(AssetManager assets, PracticeHaptics haptics) {
        this.assets = assets;
        this.haptics = haptics;
    }
    private static String type(String path) {
        switch (path) {
            case "/index.html": return "text/html";
            case "/style.css": return "text/css";
            case "/layout.js": case "/gestures.js": case "/paint.js": case "/practice.js":
                return "application/javascript";
            default: return null;
        }
    }
    private static WebResourceResponse denied(int status) {
        InputStream empty = new ByteArrayInputStream(new byte[0]);
        return new WebResourceResponse("text/plain", "UTF-8", status, "Unavailable",
                Collections.emptyMap(), empty);
    }
    @Override public WebResourceResponse shouldInterceptRequest(WebView view, WebResourceRequest req) {
        if (!"GET".equals(req.getMethod())) return denied(405);
        Uri uri = req.getUrl();
        String path = uri.getEncodedPath();
        if (path == null || !uri.toString().equals(ORIGIN + path)) return denied(403);
        String mime = type(path);
        if (mime == null) return denied(404);
        try {
            InputStream stream = assets.open("touch_practice/" + path.substring(1));
            return new WebResourceResponse(mime, "UTF-8", stream);
        } catch (IOException error) {
            android.util.Log.e("P18Practice", "Bundled practice asset unavailable", error);
            return denied(404);
        }
    }
    @Override public boolean shouldOverrideUrlLoading(WebView view, String url) {
        return true;
    }
    @Override public boolean shouldOverrideUrlLoading(WebView view, WebResourceRequest request) {
        return true;
    }
    @Override public void onPageFinished(WebView view, String url) {
        if (ENTRY.equals(url) && ENTRY.equals(view.getUrl())) haptics.connect(view);
    }
}
