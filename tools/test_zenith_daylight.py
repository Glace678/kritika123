"""【模块职责】验证同一真实工坊模块的全天日照与外观，不借浏览器截图代替数学复算。
【上游入口与下游输出】只连接隔离回环工坊；原始行与像素哈希写标准输出。
【线程模型与不变量】单 Playwright 进程双版本，浏览器沙箱始终开启；禁止任何外链。
【安全修改指南】WebGL 丢失或组件未用原算法必须失败；不宣称原版主城联调。
"""
import hashlib
import json
import math
import os
from pathlib import Path
import sys
from threading import Thread

from playwright.sync_api import expect, sync_playwright


ROOT, BASE, CHROME = map(Path, sys.argv[1:4])
ANCHORS = [0, 240, 331, 382, 720, 1062, 1134, 1200, 1439]
FUNCTION = """async () => {
  const {daylight} = await import('/zenith-daylight.js');
  const get = row => [row.skyY, ...row.sky, ...row.fog, ...row.sun, ...row.lamp, ...row.chromaticity];
  const step = 0.0001;
  const records = Array.from({length:1440}, (_, minute) => {
    const middle = daylight(minute);
    return [get(middle), get(daylight(minute-step)), get(daylight(minute+step)), middle.lampWeight];
  });
  let bad = 0;
  for (const n of [NaN, Infinity, -Infinity]) {
    try {daylight(n);} catch (error) {if (error instanceof RangeError) bad += 1;}
  }
  return {records, bad, period: [get(daylight(0)), get(daylight(1440)), get(daylight(-1440))]};
}"""


def require(ok, reason):
    if not ok:
        raise AssertionError(reason)


def independent_top_y(minute):
    sun_y = math.sqrt(3) / 2 * math.cos(math.tau * (minute / 1440 - .5))
    cut = min(max((sun_y + .11) / .23, 0), 1)
    twilight = 6 * cut ** 5 - 15 * cut ** 4 + 10 * cut ** 3
    upper = (sun_y + math.sqrt(sun_y * sun_y + .015 ** 2)) / 2
    zenith_angle = math.acos(upper)
    t = 2.6
    luminance = (4.0453 * t - 4.9710) * math.tan((4 / 9 - 2.6 / 120) *
        (math.pi - 2 * zenith_angle)) + 2.4192 - .2155 * t
    return twilight * luminance


def continuity(result):
    require(len(result["records"]) == 1440 and result["bad"] == 3, "incomplete daily scan")
    require(result["period"][0] == result["period"][1] == result["period"][2], "midnight discontinuity")
    errors = []
    slopes = []
    rows = []
    lamps = []
    for minute, (center, left, right, lamp) in enumerate(result["records"]):
        require(len(center) == len(left) == len(right) == 15, "channel count")
        require(all(math.isfinite(c) and c >= 0 for c in center), "nonfinite or negative channel")
        errors.append(abs(center[0] - independent_top_y(minute)))
        slopes.append(max(abs(pre - 2 * mid + post) / .0001 for mid, pre, post in zip(center, left, right)))
        rows.append(center)
        lamps.append(lamp)
    require(max(errors) < 2e-12, "wrong independent zenith luminance")
    require(max(slopes) < 2.5e-6, f"derivative break: {max(slopes)}")
    require(lamps[0] == lamps[1439] == 1 and lamps[720] == 0, "never enabled the lamp or daylight")
    require(all(rows[m][0] < rows[m + 1][0] for m in range(370, 720)), "before noon not rising")
    require(rows[0][0] == 0 and rows[720][0] > 4, "daylight input lacks dynamic range")
    require(rows[720][13:] != rows[0][13:], "fixed chromaticity across the day")
    return {"raw": result, "max_luminance_error": max(errors), "max_centered_derivative_gap": max(slopes),
            "range_kcd_m2": [min(r[0] for r in rows), max(r[0] for r in rows)]}


def run_server(root):
    sys.path[:0] = [str(root), str(root / 'model_viewer_upgrade')]
    import importlib
    app_code = importlib.import_module('p9_workshop')
    return app_code.server()


def pix(page):
    return page.locator('#mesh-canvas').evaluate("""c => {
       const g = c.getContext('webgl2');
       const color = new Uint8Array(4);
       const points = [[4,4],[500,310],[480,320],[528,330],[531,382]];
       return points.map(([x,y]) => {
         g.readPixels(x,y,1,1,g.RGBA,g.UNSIGNED_BYTE,color); return Array.from(color);
       });
    }""")


def check_window(browser, url):
    context = browser.new_context(viewport={"width": 1350, "height": 950})
    external, errors = [], []

    def network(route):
        if route.request.url.startswith(url + "/"):
            route.continue_()
        else:
            external.append(route.request.url)
            route.abort()

    context.route("**/*", network)
    page = context.new_page()
    page.on('pageerror', lambda error: errors.append(str(error)))
    page.goto(url + '/zenith')
    expect(page.locator('#metrics')).to_contain_text('顶点')
    expect(page.locator('#optic-profile')).to_be_enabled()
    return context, page, external, errors


def daylight_enabled(page, controls):
    page.locator("summary").filter(has_text="离线日照与夜灯").click()
    controls['setting'].check()
    expect(controls['minute']).to_be_enabled()


def actual(browser, url):
    context, page, external, errors = check_window(browser, url)
    controls = {'setting':page.locator('#daylight'), 'minute':page.locator('#day-minute'),
                'cycle':page.locator('#day-cycle'), 'report':page.locator('#daylight-report')}
    page.locator("summary").filter(has_text="实际渲染链").click()
    selector = page.locator('#optic-profile')
    image = lambda: hashlib.sha256(page.locator('#mesh-canvas').screenshot()).hexdigest()
    math_result = continuity(page.evaluate(FUNCTION))
    daylight_enabled(page, controls)
    records = {}
    for profile in ['legacy', 'cel', 'combined']:
        selector.select_option(profile)
        expect(page.locator('#mesh-canvas')).to_have_attribute('data-optics-mode', profile)
        selected = []
        for minute in ANCHORS:
            controls['minute'].fill(str(minute))
            time = f"{minute // 60:02d}:{minute % 60:02d}"
            expect(controls['report']).to_contain_text(time)
            selected.append({'minute':minute, 'pixels':pix(page), 'png':image()})
        require(len(set(row['png'] for row in selected)) >= 6, "renderer time does not affect actual pixels")
        require(selected[0]['pixels'][0][:3] != selected[4]['pixels'][0][:3], "static background")
        require(selected[0]['pixels'][1][:3] != selected[4]['pixels'][1][:3], "static mesh lighting")
        records[profile] = selected
    selector.select_option('legacy')
    page.clock.install()
    controls['minute'].fill("1439")
    controls['cycle'].check()
    page.clock.fast_forward(2000)
    expect(controls['report']).to_contain_text("00:00")
    controls['cycle'].uncheck()
    controls['setting'].uncheck()
    expect(controls['minute']).to_be_disabled()
    expect(controls['cycle']).to_be_disabled()
    require(not external and not errors, "Unexpected network use or page errors: " + repr([external, errors]))
    out = {"profiles":records, "math":math_result, "disabled":image(), "browser":browser.version,
           "pid":os.getpid(), "requests_outside_loopback":0, "page_errors":0}
    context.close()
    return out


def main():
    # The two roots serve the exact same entry point and node names, independently.
    if len(sys.argv) == 5:
        with run_server(BASE) as app, sync_playwright() as api:
            thread = Thread(target=app.serve_forever, daemon=True)
            thread.start()
            with browser_form(api) as browser:
                context, page, external, errors = check_window(browser, f"http://127.0.0.1:{app.server_port}")
                require(not external and not errors, "baseline network or browser error")
                print(hashlib.sha256(page.locator('#mesh-canvas').screenshot()).hexdigest())
                context.close()
            app.shutdown()
            thread.join(timeout=3)
        return
    with run_server(ROOT) as app, sync_playwright() as api:
        thread = Thread(target=app.serve_forever, daemon=True)
        thread.start()
        with browser_form(api) as browser:
            result = actual(browser, f"http://127.0.0.1:{app.server_port}")
            print(json.dumps(result, sort_keys=True, ensure_ascii=False, allow_nan=False))
        app.shutdown()
        thread.join(timeout=3)


def browser_form(api):
    return api.chromium.launch(executable_path=str(CHROME), headless=True, chromium_sandbox=True,
        args=["--disable-background-networking", "--disable-component-update", "--use-angle=swiftshader",
             "--enable-unsafe-swiftshader", "--disable-dev-shm-usage"])


if __name__ == '__main__':
    main()
