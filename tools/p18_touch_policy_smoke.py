"""【模块职责】浏览器内验证同一组受控移动能力是否命中与 Python 同源的目标。
【上游入口与下游输出】只在本机练习页合成 JS 能力事件和指针；报告真实 DOM 绘制次数。
【线程模型与不变量】这不是 Android/iOS 系统送来的热信号，也不是实体刷新率或温度测量。
【安全修改指南】始终保留 capabilities 与游戏效果、触觉、真实设备热行为的清晰边界。
"""

import json

from common import p18_device_facts as devices
from common import p18_device_policy as policy

DESCRIPTIONS = (
    {"os": "Android", "soc": "Kirin 980", "apis": ["gles3.2"]},
    {"os": "Android", "soc": "Kirin 9010", "apis": ["vulkan1.2"]},
    {"os": "Android", "soc": "Tensor", "apis": ["vulkan1.2"]},
    {"os": "Android", "soc": "Tensor G5", "apis": ["vulkan1.3"]},
    {"os": "Android", "soc": "SM7325", "apis": ["gles3.2"]},
    {"os": "iOS", "apple_family": 4, "apis": ["metal"]},
    {"os": "iPadOS", "apple_family": 7, "apis": ["metal", "metal3"]},
    {"os": "Android", "soc": "Snapdragon 8 Gen 3", "apis": ["vulkan1.3"]},
)


def submit(page, data):
    page.evaluate("value => window.dispatchEvent(new CustomEvent('p18-facts',{detail:value}))", data)
    text = page.locator("#host-output").get_attribute("data-policy")
    return json.loads(text)


def routing(page):
    result = {}
    for source in DESCRIPTIONS:
        data = {"refresh_hz": 120} | source
        native = submit(page, data)
        canonical = policy.resolve(devices.parse(data))
        for key in ("id", "backend", "render_cap_hz", "owned_motion_cache_kib"):
            if native[key] != canonical[key]:
                raise ValueError("portable/Python policy mismatch on " + key)
        result[native["id"]] = native["render_cap_hz"]
    missing = submit(page, {"os": "Android", "soc": "Snapdragon 788", "apis": ["gles3.2"]})
    if missing["id"] is not None:
        raise ValueError("undeclared chip name was silently accepted")
    return result


def pending_cap_change(page):
    """Observe native timer cancellation after a host restores the practice frame budget."""
    result = page.evaluate("""async () => {
      const pad = document.getElementById('pad'), cursor = document.getElementById('cursor');
      const cap = hz => dispatchEvent(new CustomEvent('p18-frame-cap', { detail: hz }));
      // Start from an actual idle render, so the low budget must schedule a long timer.
      await new Promise(resolve => {
        const seen = new MutationObserver(() => { seen.disconnect(); resolve(); });
        seen.observe(cursor, {childList:true}); cap(0);
      });
      const later=window.setTimeout, cancel=window.clearTimeout, frame=window.requestAnimationFrame;
      let slow=null, removed=false, replacement=false, raised=false;
      window.setTimeout=function(fn, ms, ...args) {
        const id=later.call(window, fn, ms, ...args);
        if (!raised && ms>100) slow=id;
        if (raised && ms<100) replacement=true;
        return id;
      };
      window.clearTimeout=function(id) {
        if (slow !== null && id===slow) removed=true;
        return cancel.call(window,id);
      };
      window.requestAnimationFrame=function(fn) {
        if (raised) replacement=true;
        return frame.call(window,fn);
      };
      try {
        cap(1); raised=true; cap(120);
        return {slow_timer_armed:slow!==null, stale_timer_cancelled:removed,
                new_budget_scheduled:replacement, selected_hz:Number(pad.dataset.frameCap)};
      } finally {
        window.setTimeout=later; window.clearTimeout=cancel; window.requestAnimationFrame=frame;
        cap(0);
      }
    }""")
    if result != {"slow_timer_armed": True, "stale_timer_cancelled": True,
                  "new_budget_scheduled": True, "selected_hz": 120}:
        raise ValueError("new mobile frame budget left the old draw pending: " + str(result))
    return result


def frame_sample(page, touch):
    switched = pending_cap_change(page)
    data = {"os": "iOS", "apple_family": 4, "apis": ["metal"], "refresh_hz": 60, "thermal": "critical"}
    selected = submit(page, data)
    if selected["render_cap_hz"] != 30 or page.locator("#pad").get_attribute("data-frame-cap") != "30":
        raise ValueError("practice drawing loop did not receive the critical 30 Hz cap")
    bounds = page.locator("#pad").bounding_box()
    start = bounds["x"] + bounds["width"] * 0.20, bounds["y"] + bounds["height"] * 0.70
    page.evaluate("""() => {
        window.p18PaintSample = {frames:0, start:performance.now()};
        window.p18PaintSample.monitor = new MutationObserver(() => window.p18PaintSample.frames++);
        window.p18PaintSample.monitor.observe(document.getElementById('cursor'), {childList:true});
    }""")
    touch.packet("touchStart", [(45, start)])
    touch.packet("touchMove", [(45, (start[0] + 40, start[1]))])
    axis = page.locator("#axes").inner_text()
    page.wait_for_timeout(520)
    sample = page.evaluate("""() => {
        const test = window.p18PaintSample; test.monitor.disconnect();
        return {frames:test.frames, window_ms:performance.now()-test.start};
    }""")
    touch.packet("touchEnd")
    if not 2 <= sample["frames"] <= sample["window_ms"] / 30 + 3 or "0.87,0.00" not in axis:
        raise ValueError("drawing cadence or independently delivered pointer axis differs")
    sample["cap_change_with_pending_timer"] = switched
    sample["axis_while_capped"] = axis
    sample["source"] = "synthetic native event, real DOM; not physical panel timing"
    submit(page, {})
    return sample

def held_movement(page, touch, cap, hold_ms=650):
    "Measure submitted practice displacement, not just executed rendering callbacks."
    page.evaluate("(hz) => dispatchEvent(new CustomEvent('p18-frame-cap',{detail:hz}))", cap)
    pad = page.locator("#pad")
    box = pad.bounding_box()
    start = box["x"] + box["width"] * .22, box["y"] + box["height"] * .72
    actor = pad.locator("[data-actor=practice]")
    before = float(actor.get_attribute("cx"))
    page.evaluate("""() => {
        const p=document.getElementById("pad"), t=window.__p22MotionClock={};
        p.addEventListener("pointermove", () => t.move=performance.now(), {capture:true,once:true});
        p.addEventListener("pointerup", () => t.up=performance.now(), {capture:true,once:true});
    }""")
    touch.packet("touchStart", [(21, start)])
    touch.packet("touchMove", [(21, (start[0] + 40, start[1]))])
    page.wait_for_timeout(hold_ms)
    touch.packet("touchEnd")
    page.wait_for_timeout(1000 / cap + 85)
    actual = float(actor.get_attribute("cx")) - before
    fit = page.evaluate("""() => {
      const t=window.__p22MotionClock;
      return (t.up-t.move)/1000 * window.P18Layout.axis({x:0,y:0},{x:40,y:0}).x
        * document.getElementById("pad").clientWidth * .1;
    }""")
    assert fit > 0, "missing real touch move/release timing"
    return {"render_cap_hz": cap, "expected_svg_pixels": fit, "observed_svg_pixels": actual,
            "fraction": actual / fit}


def permission_after_blur(page):
    "A controlled permission response exercises lifecycle; no real phone sensor is claimed."
    page.evaluate("""() => Object.defineProperty(window,'DeviceMotionEvent',{
      configurable:true, value:{requestPermission:()=>new Promise(r=>window.__p22Grant=r)}})""")
    button = page.locator("#gyro")
    button.click()
    page.evaluate("() => { dispatchEvent(new Event('blur')); window.__p22Grant('granted'); }")
    page.evaluate("() => Promise.resolve()")
    late = button.get_attribute("aria-pressed")
    if late == "true":
        button.click()
    button.click()
    page.evaluate("() => window.__p22Grant('granted')")
    page.evaluate("() => Promise.resolve()")
    current = button.get_attribute("aria-pressed")
    button.click()
    return {"late_grant_after_blur": late == "true", "fresh_grant_accepted": current == "true"}
