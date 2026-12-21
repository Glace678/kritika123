/* 【模块职责】只读取普通 Android API 报告的能力、内存、供电状态和热压等级。
 * 【上游入口与下游输出】系统公开接口 → 当前应用自己的静态练习页；无网络、设备序列号或用户账户。
 * 【线程模型与不变量】UI 线程前台订阅，暂停即注销；不把状态等级换算成温度或性能结果。
 * 【安全修改指南】不查询隐藏 API，不起 GL 上下文猜 GPU，不采集唯一标识符。 */
package org.jfzr.p18.practice;

import android.app.Activity;
import android.app.ActivityManager;
import android.content.BroadcastReceiver;
import android.content.Context;
import android.content.Intent;
import android.content.IntentFilter;
import android.content.pm.FeatureInfo;
import android.content.pm.PackageManager;
import android.os.Build;
import android.os.PowerManager;
import android.webkit.WebView;
import org.json.JSONArray;
import org.json.JSONException;
import org.json.JSONObject;

final class PracticeFacts {
  private PracticeFacts() {}

  static void deliver(WebView view) {
    if (!PracticeAssets.ENTRY.equals(view.getUrl())) {
      return;
    }
    Activity owner = (Activity) view.getContext();
    try {
      String encoded =
          collect(owner).toString().replace("\u2028", "\\u2028").replace("\u2029", "\\u2029");
      view.evaluateJavascript(
          "window.dispatchEvent(new CustomEvent('p18-facts',{detail:" + encoded + "}))", null);
    } catch (JSONException error) {
      android.util.Log.w("P18Practice", "Cannot encode local device capability report", error);
    }
  }

  private static JSONObject collect(Activity app) throws JSONException {
    JSONObject result = new JSONObject();
    result.put("os", "Android");
    result.put("device", Build.MODEL);
    result.put("soc", Build.VERSION.SDK_INT >= 31 ? Api31.soc() : "");
    result.put("gpu", "");
    result.put(
        "refresh_hz", Math.round(app.getWindowManager().getDefaultDisplay().getRefreshRate()));
    ActivityManager am = (ActivityManager) app.getSystemService(Context.ACTIVITY_SERVICE);
    ActivityManager.MemoryInfo info = new ActivityManager.MemoryInfo();
    am.getMemoryInfo(info);
    result.put("ram_mib", info.totalMem / 1048576);
    result.put("free_mib", info.availMem / 1048576);
    PowerManager power = (PowerManager) app.getSystemService(Context.POWER_SERVICE);
    result.put("power", power.isPowerSaveMode() ? "low-power" : "normal");
    result.put("thermal", Build.VERSION.SDK_INT >= 29 ? Api29.thermal(power) : "unknown");
    result.put("apis", apis(am, app.getPackageManager()));
    return result;
  }

  private static JSONArray apis(ActivityManager am, PackageManager pm) {
    JSONArray result = new JSONArray();
    int gl = am.getDeviceConfigurationInfo().reqGlEsVersion;
    if (gl >= 0x30000) {
      result.put("gles3.0");
    }
    if (gl >= 0x30002) {
      result.put("gles3.2");
    }
    if (Build.VERSION.SDK_INT >= 24) {
      Api24.graphics(pm, result);
    }
    return result;
  }

  static Runnable subscribe(Activity owner, WebView view) {
    BroadcastReceiver battery =
        new BroadcastReceiver() {
          @Override
          public void onReceive(Context context, Intent intent) {
            deliver(view);
          }
        };
    IntentFilter change = new IntentFilter(PowerManager.ACTION_POWER_SAVE_MODE_CHANGED);
    if (Build.VERSION.SDK_INT >= 33) {
      Api33.register(owner, battery, change);
    } else {
      owner.registerReceiver(battery, change);
    }
    Runnable heat = Build.VERSION.SDK_INT >= 29 ? Api29.watch(owner, view) : null;
    return () -> {
      owner.unregisterReceiver(battery);
      if (heat != null) {
        heat.run();
      }
    };
  }

  private static final class Api24 {
    static void graphics(PackageManager pm, JSONArray result) {
      for (FeatureInfo feature : pm.getSystemAvailableFeatures()) {
        if (!PackageManager.FEATURE_VULKAN_HARDWARE_VERSION.equals(feature.name)) {
          continue;
        }
        if (feature.version >= ((1 << 22) | (2 << 12))) {
          result.put("vulkan1.2");
        }
        if (feature.version >= ((1 << 22) | (3 << 12))) {
          result.put("vulkan1.3");
        }
      }
    }
  }

  private static final class Api29 {
    static String thermal(PowerManager service) {
      int state = service.getCurrentThermalStatus();
      if (state >= PowerManager.THERMAL_STATUS_CRITICAL) {
        return "critical";
      }
      if (state >= PowerManager.THERMAL_STATUS_SEVERE) {
        return "severe";
      }
      if (state >= PowerManager.THERMAL_STATUS_LIGHT) {
        return "fair";
      }
      return "nominal";
    }

    static Runnable watch(Activity owner, WebView view) {
      PowerManager service = (PowerManager) owner.getSystemService(Context.POWER_SERVICE);
      PowerManager.OnThermalStatusChangedListener listener = state -> deliver(view);
      service.addThermalStatusListener(owner.getMainExecutor(), listener);
      return () -> service.removeThermalStatusListener(listener);
    }
  }

  private static final class Api31 {
    static String soc() {
      return Build.SOC_MODEL;
    }
  }

  private static final class Api33 {
    static void register(Activity owner, BroadcastReceiver receiver, IntentFilter filter) {
      owner.registerReceiver(receiver, filter, Context.RECEIVER_NOT_EXPORTED);
    }
  }
}
