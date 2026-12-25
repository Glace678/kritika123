"""【职责】正常登录自有临时操作员的只读控制台，查看当前 JVM 遥测。
【上下游】实际 Chromium 表单取服务端视图；选测真实事件曲线和离线外壳。
【不变量】不读取会话令牌；调图表时钟只影响专用临时页面，不影响性能门禁。
【修改指南】用正常登录和 DOM 画出的数据点检验，勿虚构事件或数据库。"""

import json, os, secrets, subprocess, tempfile
from pathlib import Path


# Observe only the owned, visible 2-D trace. The HTTP snapshots still come from the real fixture JVM.
DASHBOARD_CLOCK = """
(() => {
  const wall = Date.now.bind(Date), mono = performance.now.bind(performance);
  const view = window.ownedChartWindow = {offset:0, paths:[]};
  Date.now = () => wall() + view.offset;
  Object.defineProperty(performance, "now", {value:() => mono() + view.offset});
  const context = CanvasRenderingContext2D.prototype;
  const begin = context.beginPath, line = context.lineTo, stroke = context.stroke;
  const traces = new WeakMap();
  context.beginPath = function(...args) { traces.set(this, []); return begin.apply(this, args); };
  context.lineTo = function(x, y) { traces.get(this)?.push(x); return line.call(this, x, y); };
  context.stroke = function(...args) {
    if (this.canvas.getAttribute("aria-label")?.startsWith("在线角色") && this.strokeStyle === "#acf6a5") {
      const xs = traces.get(this).slice(), html = document.documentElement;
      view.paths.push({offset:view.offset, x:xs});
      if (!view.offset && xs.length >= 2) html.dataset.chartReady = "true";
      if (view.offset === 61500) {
        if (!html.dataset.chartFirst) html.dataset.chartFirst = JSON.stringify(xs);
        else if (!html.dataset.chartSecond) html.dataset.chartSecond = JSON.stringify(xs);
      }
    }
    return stroke.apply(this, args);
  };
})();
"""


def dashboard_window(page):
    """Advance this temporary page clock only; two real server events must cross the new window."""
    root = page.locator("html")
    page.locator("html[data-chart-ready]").wait_for(timeout=9000)
    page.evaluate("() => { window.ownedChartWindow.offset = 61500; }")
    page.locator("html[data-chart-first]").wait_for(timeout=6500)
    page.locator("html[data-chart-second]").wait_for(timeout=6500)
    first = json.loads(root.get_attribute("data-chart-first"))
    second = json.loads(root.get_attribute("data-chart-second"))
    return {"temporary_page_clock_gap_ms": 61500, "first_after_gap": first, "second_after_gap": second}


def offline_shell(page):
    """Verify the normal local service worker, not the private API, supplies presentation files offline."""
    page.evaluate("""async () => {
      await navigator.serviceWorker.ready;
      if (!navigator.serviceWorker.controller) {
        await new Promise(resolve => navigator.serviceWorker.addEventListener(
          'controllerchange', resolve, {once:true}));
      }
    }""")
    keys = page.evaluate("""async () => {
      const names = (await caches.keys()).filter(n => n.startsWith('p9-console-'));
      const cache = await caches.open(names[0]);
      return (await cache.keys()).map(r => new URL(r.url).pathname).sort();
    }""")
    assert not any(path.startswith("/api/") for path in keys)
    page.context.set_offline(True)
    try:
        for path in keys:
            assert page.evaluate("async path => (await fetch(path)).status", path) == 200
    finally:
        page.context.set_offline(False)
    return keys


class Operator:
    def __init__(self, java, classes, jar, lib):
        self.tmp = tempfile.TemporaryDirectory(prefix="p18-perf-authorized-ui-")
        self.once = secrets.token_urlsafe(28)
        paths = os.pathsep.join(
            (str(classes.resolve()), str(jar.resolve()), str(lib.resolve() / "*"))
        )
        args = [
            str(java.resolve()),
            "-XX:ActiveProcessorCount=2",
            "-cp",
            paths,
            "org.jfzr.runtime.p18.SelfPerfHttpWitness",
            str(Path(self.tmp.name) / "new.sqlite"),
        ]
        self.proc = subprocess.Popen(
            args,
            cwd=self.tmp.name,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            text=True,
        )
        self.proc.stdin.write(self.once + "\n")
        self.proc.stdin.flush()

    def verify(self, browser, *, dashboard=False):
        row = next(
            (x for x in self.proc.stdout if x.startswith("P26_LOCAL_BROWSER ")), None
        )
        if row is None:
            raise RuntimeError("isolated read-only operator fixture did not start")
        port = int(row.split()[1])
        url = "http://127.0.0.1:" + str(port)
        page = browser.new_page()
        page.set_default_timeout(1800)
        if dashboard:
            page.add_init_script(DASHBOARD_CLOCK)
        try:
            page.goto(url, wait_until="domcontentloaded")
            page.locator("#login input[name=user]").fill("operator")
            page.locator("#login input[name=password]").fill(self.once)
            with page.expect_response(
                lambda r: r.url == url + "/api/login", timeout=2000
            ) as login:
                page.locator("#login button").click()
            assert login.value.status == 200
            extra = {}
            if dashboard:
                extra["one_minute_window"] = dashboard_window(page)
            tab = page.get_by_role("button", name="性能遥测", exact=False)
            with page.expect_response(
                lambda r: r.url == url + "/api/view?view=telemetry", timeout=2200
            ) as view:
                tab.click()
            assert view.value.status == 200
            data = view.value.json()
            assert data["rows"][0]["source"] == "current_server_JVM"
            page.locator("#grid").filter(has_text="current_server_JVM").wait_for()
            if dashboard:
                extra["offline_presentation_only"] = offline_shell(page)
            return dict(
                **extra,
                ordinary_browser_form_login=200,
                operator_read=200,
                visible_table=True,
                write_access=False,
                actual_current_server_jvm=True,
                copied_session_tokens=False,
                real_accounts=0,
            )
        finally:
            page.close()

    def close(self):
        if self.proc.poll() is None:
            self.proc.stdin.write("stop\n")
            self.proc.stdin.flush()
            try:
                self.proc.wait(timeout=0.45)
            except subprocess.TimeoutExpired:
                self.proc.terminate()
                self.proc.wait(timeout=1)
        self.once = None
        self.tmp.cleanup()
