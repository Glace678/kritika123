"""【模块职责】一次真实回环浏览器触控冒烟；无真机、GPU、游戏或外部数据。
【上下游】独立启动工坊与已安装的沙箱 Chromium，发浏览器触摸事件，输出 JSON。
【不变量】拒绝非回环请求；原始客户端不启动，日志仅含合成面板信号。
【安全修改指南】只验证可观察状态；不要以仿真数据声称 iOS、温控或原版游戏验收通过。
"""

import argparse
import json
import os
from pathlib import Path
import re
import subprocess
import sys
from time import monotonic
from playwright.sync_api import expect, sync_playwright
import p18_touch_policy_smoke as hardware_policy


class Touch:
    def __init__(self, page):
        self.page = page
        self.cdp = page.context.new_cdp_session(page)

    def point(self, name):
        circle = self.page.locator('[data-key="' + name + '"]')
        r = circle.bounding_box()
        return r["x"] + r["width"] / 2, r["y"] + r["height"] / 2

    def packet(self, phase, points=()):
        data = [{"id": ident, "x": xy[0], "y": xy[1]} for ident, xy in points]
        self.cdp.send("Input.dispatchTouchEvent", {"type": phase, "touchPoints": data})

    def run(self, name, delta=None, duration=0):
        p = self.point(name)
        self.packet("touchStart", [(19, p)])
        if duration:
            self.page.wait_for_timeout(duration)
        if delta:
            self.packet("touchMove", [(19, (p[0] + delta[0], p[1] + delta[1]))])
        self.packet("touchEnd")

    def event(self):
        return json.loads(self.page.locator("#feed").get_attribute("data-detail"))


def session(page):
    t = Touch(page)
    t.run("dodge")
    assert t.event()["kind"] == "dodge"
    t.run("lock")
    assert t.event()["enabled"]
    t.run("ex")
    assert t.event()["kind"] == "lock"
    t.run("ex", (-50, 0), 275)
    assert t.event()["kind"] == "ex"
    t.run("wheel", (-55, -18))
    aimed = t.event()
    assert aimed["kind"] == "skill" and aimed["slot"] == 1
    w, cancel = t.point("wheel"), t.point("cancel")
    t.run("wheel", (cancel[0] - w[0], cancel[1] - w[1]))
    assert t.event()["kind"] == "skill-cancel"
    return t, aimed


def multi_and_hold(t):
    page = t.page
    rect = page.locator("#pad").bounding_box()
    stick = rect["x"] + rect["width"] * 0.22, rect["y"] + rect["height"] * 0.72
    guard = t.point("guard")
    t.packet("touchStart", [(4, stick), (27, guard)])
    altered = (stick[0] + 40, stick[1])
    t.packet("touchMove", [(4, altered), (27, guard)])
    assert t.event()["kind"] == "guard-on"
    axis = page.locator("#axes").inner_text()
    assert "0.87,0.00" in axis
    t.packet("touchCancel")
    assert t.event()["kind"] == "guard-off"
    assert "0.00,0.00" in page.locator("#axes").inner_text()
    a = t.point("attack")
    t.packet("touchStart", [(39, a)])
    first = t.event()["serial"]
    page.wait_for_timeout(380)
    repeated = t.event()["serial"]
    assert repeated > first
    t.packet("touchEnd")
    page.wait_for_timeout(325)
    assert t.event()["serial"] == repeated
    return {"axis_before_cancel": axis, "held_attack_requests": repeated - first + 1}


def mirrored(t):
    page = t.page
    page.locator("#fingers").select_option("4")
    page.locator("#left").check()
    t.run("wheel", (55, -18))
    assert t.event()["slot"] == 1
    before = t.point("ex")
    page.locator("#edit").click()
    t.run("ex", (0, 60))
    page.locator("#edit").click()
    after = t.point("ex")
    assert abs(after[1] - before[1] - 60) < 2
    page.reload(wait_until="domcontentloaded")
    page.locator("#fingers").select_option("4")
    page.locator("#left").check()
    saved = t.point("ex")
    assert abs(saved[1] - after[1]) < 2
    page.locator("#defaults").click()
    baseline = t.point("ex")
    assert abs(baseline[1] - before[1]) < 2
    rect = page.locator("#pad").bounding_box()
    start = rect["x"] + rect["width"] * 0.51, rect["y"] + rect["height"] * 0.51
    t.packet("touchStart", [(83, start)])
    t.packet("touchMove", [(83, (start[0] + 15, start[1] + 11))])
    t.packet("touchEnd")
    looked = page.locator("#axes").get_attribute("data-look")
    assert looked and looked != "0.000,0.000"
    return {"mirrored_slot": 1, "saved_move_pixels": round(saved[1] - before[1]), "slide_look": looked}


def local_button(page, key):
    circle = page.locator('[data-key="' + key + '"]')
    return tuple(float(circle.get_attribute(axis)) for axis in ("cx", "cy"))


def moved_button_destinations(touch, screenshot=None):
    page = touch.page
    page.locator("#fingers").select_option("2")
    page.locator("#left").uncheck()
    page.locator("#defaults").click()
    page.locator("#edit").click()
    pad = page.locator("#pad").bounding_box()
    old_dodge = local_button(page, "dodge")
    old_attack = local_button(page, "attack")
    target = (pad["width"] * .63, pad["height"] * .45)
    difference = lambda to, was: (to[0] - was[0], to[1] - was[1])
    touch.run("dodge", difference(target, old_dodge))
    touch.run("attack", difference(old_dodge, old_attack))
    page.locator("#edit").click()
    edited = {key: local_button(page, key) for key in ("attack", "dodge")}
    assert max(abs(x) for x in difference(edited["attack"], old_dodge)) < 2
    assert max(abs(x) for x in difference(edited["dodge"], target)) < 2
    page.reload(wait_until="load")
    restored = {key: local_button(page, key) for key in edited}
    assert max(abs(x) for x in difference(restored["attack"], edited["attack"])) < 2, (
        "reloaded attack lost the vacated dodge position", edited, restored)
    assert max(abs(x) for x in difference(restored["dodge"], edited["dodge"])) < 2
    touch.run("attack")
    assert touch.event()["kind"] == "attack"
    touch.run("dodge")
    assert touch.event()["kind"] == "dodge"
    if screenshot is not None:
        page.screenshot(path=str(screenshot))
    return {"edited": edited, "restored": restored, "recovered_intents": ["attack", "dodge"]}


def viewport_ownership(touch):
    """A real viewport resize with unchanged panel dimensions must not release a held guard."""
    page = touch.page
    viewport = page.viewport_size
    geometry = page.locator("#pad").evaluate("""pad => {
      const [width, height] = [pad.clientWidth, pad.clientHeight];
      Object.assign(pad.style, {width:width+"px", height:height+"px", flex:"none"});
      window.__practiceWindowResizeCount = 0;
      window.__practiceCapturedPointerId = null;
      pad.addEventListener("pointerdown", e => window.__practiceCapturedPointerId = e.pointerId);
      window.addEventListener("resize", () => window.__practiceWindowResizeCount++);
      return [width,height];
    }""")
    page.evaluate("() => new Promise(r => requestAnimationFrame(() => requestAnimationFrame(r)))")
    touch.packet("touchStart", [(41, touch.point("guard"))])
    assert touch.event()["kind"] == "guard-on"
    capture = page.evaluate("window.__practiceCapturedPointerId")
    assert isinstance(capture, int) and page.locator("#pad").evaluate(
        "(p,id) => p.hasPointerCapture(id)", capture)
    page.set_viewport_size({"width": viewport["width"] - 12, "height": viewport["height"]})
    page.evaluate("() => new Promise(r => requestAnimationFrame(() => requestAnimationFrame(r)))")
    assert page.evaluate("() => window.__practiceWindowResizeCount") > 0
    measured = page.locator("#pad").evaluate("p => [p.clientWidth,p.clientHeight]")
    assert measured == geometry, (geometry, measured)
    assert touch.event()["kind"] == "guard-on", "unchanged screen pad released the held guard"
    assert page.locator("#pad").evaluate("(p,id) => p.hasPointerCapture(id)", capture)
    page.locator("#pad").evaluate("(p,w) => p.style.width = (w-28)+'px'", geometry[0])
    expect(page.locator("#feed")).to_have_attribute("data-last", "guard-off")
    assert not page.locator("#pad").evaluate("(p,id) => p.hasPointerCapture(id)", capture), (
        "real geometry reset left an inactive finger captured")
    touch.packet("touchEnd")
    page.locator("#pad").evaluate("p => p.removeAttribute('style')")
    page.set_viewport_size(viewport)
    page.evaluate("() => new Promise(r => requestAnimationFrame(() => requestAnimationFrame(r)))")
    return {"unchanged_pad": measured, "window_resize_held": True, "real_pad_resize_released": True,
            "real_pointer_capture_released": True}


def single_edit_owner(touch):
    """Two independent contacts on one edit button may commit only the first finger's destination."""
    page = touch.page
    page.locator("#fingers").select_option("2")
    page.locator("#left").uncheck()
    page.locator("#defaults").click()
    page.locator("#edit").click()
    pad = page.locator("#pad").bounding_box()
    start = touch.point("ex")
    targets = page.locator("#pad").evaluate("""pad => {
      const L = window.P18Layout, points = [];
      for (let y = 55; y < pad.clientHeight-45; y += 14) {
        for (let x = 110; x < pad.clientWidth-120; x += 23) {
          const l = L.make(pad.clientWidth, pad.clientHeight, 2, false);
          if (Math.hypot(x-l.buttons.ex.x,y-l.buttons.ex.y) < 60) continue;
          if (points.length && Math.hypot(x-points[0][0],y-points[0][1]) < 70) continue;
          if (L.relocate(l,"ex",{x,y})) points.push([x,y]);
          if (points.length === 2) return points;
        }
      }
      return points;
    }""")
    assert len(targets) == 2
    global_xy = [(pad["x"] + x, pad["y"] + y) for x, y in targets]
    touch.packet("touchStart", [(51, start)])
    touch.packet("touchStart", [(51, start), (52, (start[0] + 1, start[1]))])
    touch.packet("touchMove", [(51, global_xy[0]), (52, global_xy[1])])
    touch.packet("touchEnd")
    actual = local_button(page, "ex")
    assert max(abs(a - b) for a, b in zip(actual, targets[0])) < 2, (
        "second contact moved held key", actual, targets)
    page.locator("#edit").click()
    page.locator("#defaults").click()
    return {"first": targets[0], "second": targets[1], "saved": list(actual)}


def check_assets(page, origin, link, seen):
    for n in (
        "layout.js",
        "gestures.js",
        "paint.js",
        "practice.js",
        "tier-data.js",
        "host.js",
        "style.css",
    ):
        assert seen[link + n] == 200
    assert page.request.get(origin + link + "not-allowed.txt").status == 404
    assert (
        page.request.get(origin + link, headers={"Origin": "https://example.invalid"}).status == 403
    )


def check(pw, args, origin):
    browser = pw.chromium.launch(
        executable_path=str(args.chromium),
        chromium_sandbox=True,
        headless=True,
        args=[
            "--disable-background-networking",
            "--disable-component-update",
            "--use-angle=swiftshader",
        ],
    )
    try:
        context = browser.new_context(
            viewport={"width": 840, "height": 425}, is_mobile=True, has_touch=True
        )
        page = context.new_page()
        failures = []
        seen = {}
        page.on("pageerror", lambda e: failures.append(str(e)))
        page.on("response", lambda r: seen.update({r.url.removeprefix(origin): r.status}))
        page.route(
            "**/*", lambda r: r.continue_() if r.request.url.startswith(origin + "/") else r.abort()
        )
        link = "/zenith/touch-practice/"
        page.goto(origin + link, wait_until="load", timeout=4500)
        native_routes = hardware_policy.routing(page)
        native_frame_sample = hardware_policy.frame_sample(page, Touch(page))
        page.reload(wait_until="load")
        page.wait_for_selector("[data-actor=practice]")
        held = hardware_policy.held_movement(page, Touch(page), 10)
        assert abs(held["fraction"] - 1.) < .10, "frame cap changed held movement"
        permission = hardware_policy.permission_after_blur(page)
        assert not permission["late_grant_after_blur"] and permission["fresh_grant_accepted"]
        page.reload(wait_until="load")
        t, aim = session(page)
        result = {**multi_and_hold(t), "viewport_ownership": viewport_ownership(t),
                  "single_edit_owner": single_edit_owner(t), **mirrored(t)}
        result["restored_two_moved_keys"] = moved_button_destinations(
            t, args.output.with_name("touch-restored-keys.png"))
        assert not failures, failures
        check_assets(page, origin, link, seen)
        return dict(
            result,
            scope="Chromium synthetic touch; no physical device or game",
            aim=aim, held_movement=held, controlled_motion_permission=permission,
            browser=browser.version,
            viewport=[840, 425],
            local_assets=7,
            synthetic_mobile_policy_routes=native_routes,
            critical_frame_sample=native_frame_sample,
            errors=failures,
        )
    finally:
        browser.close()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--chromium", type=Path, required=True)
    ap.add_argument("--output", type=Path, required=True)
    args = ap.parse_args()
    script = Path(__file__).resolve().parents[1] / "model_viewer_upgrade" / "p9_workshop.py"
    env = dict(os.environ, PYTHONPATH=str(script.parent.parent) + os.pathsep + str(script.parent))
    start = monotonic()
    srv = subprocess.Popen(
        [sys.executable, "-u", str(script), "--port", "0"],
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
    )
    try:
        origin = None
        for line in srv.stdout:
            m = re.search(r"Open (http://127[.]0[.]0[.]1:[0-9]+)", line)
            if m:
                origin = m.group(1)
                break
        if not origin:
            raise RuntimeError("local workshop failed to start")
        with sync_playwright() as pw:
            result = check(pw, args, origin)
        result["wall_seconds"] = round(monotonic() - start, 2)
        args.output.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf8")
        print(json.dumps(result, ensure_ascii=False))
    finally:
        srv.terminate()
        try:
            srv.wait(timeout=2)
        except subprocess.TimeoutExpired:
            srv.kill()
            srv.wait()


if __name__ == "__main__":
    main()
