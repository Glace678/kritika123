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


def frame_sample(page, touch):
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
    sample["axis_while_capped"] = axis
    sample["source"] = "synthetic native event, real DOM; not physical panel timing"
    submit(page, {})
    return sample
