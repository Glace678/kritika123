"""【职责】真实浏览器用真实本机 Java 道场观测 F9、格挡反馈、两种下载；不发到公网。
【上下游】明确选择的本机 Chromium、JVM/包/非玩家资料索引→截图与性能数值摘要。
【不变量】只用显示的控件和内容，不降低 CSP、认证，不记录其他页键入内容。
【修改指南】浏览器画布提交与人眼看到像素不同；不能把软件下的分辨率/功耗当设备验收。
"""

import argparse, hashlib, json, os, re, subprocess, sys, time
from pathlib import Path
from playwright.sync_api import sync_playwright
from p18_perf_operator_browser import Operator

ROOT = Path(__file__).resolve().parents[1]


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def test(page, base, folder, steady_seconds=0):
    navigation_started = time.perf_counter()
    response = page.goto(base + "/zenith", wait_until="domcontentloaded", timeout=20000)
    if response is None or not response.ok:
        raise RuntimeError("Local workshop homepage did not return a successful document")
    navigation_ready_ms = (time.perf_counter() - navigation_started) * 1000
    page.get_by_role("link", name="实时道场").click()
    page.locator("#begin:not([disabled])").wait_for()
    page.locator("#mode").select_option("authored-practice")
    page.locator("#begin").click()
    page.locator(
        "#arena[data-mode='authored_practice'],#arena[data-mode='AUTHORED_PRACTICE'],#arena[data-mode='authored-practice']"
    ).first.wait_for()
    for i in range(1, 4):
        page.keyboard.press("F9")
        page.locator("#perf-hud[data-level='" + str(i) + "']").wait_for()
    page.locator("#perf-line").filter(has_text=re.compile(r"RTT [0-9]")).wait_for()
    if steady_seconds:
        # Deliberate observation period with the normal 20 Hz owner and visible HUD. No samples are reset.
        page.wait_for_timeout(steady_seconds * 1000)
    page.keyboard.down("g")
    try:
        page.locator("#arena[data-player-guard='true']").wait_for()
        page.locator("#perf-extended").filter(
            has_text=re.compile(r"格挡→匹配画布 [0-9]")
        ).wait_for()
        field = page.locator("#perf-command")
        field.fill("/perf report")
        field.press("Enter")
        page.locator("#perf-json").filter(
            has_text="authoritative_dojo_tick_wall"
        ).wait_for()
        fresh = json.loads(page.locator("#perf-json").inner_text())
        assert (
            fresh["guard_ack_state_to_canvas_submit_p50_ms"] >= 0
            and fresh["authoritative_owner"]["samples"] > 0
        )
    finally:
        page.keyboard.up("g")
    files = {}
    for ext in ("json", "csv"):
        with page.expect_download(timeout=2000) as one:
            page.locator("#perf-export-" + ext).click()
        output = folder / ("operator-report." + ext)
        one.value.save_as(str(output))
        files[ext] = digest(output)
    payload = json.loads((folder / "operator-report.json").read_text(encoding="utf8"))
    assert (
        payload["net"]["wire_packet_loss"] is None
        and payload["physical_input_to_photon_ms"] is None
    )
    assert (
        (folder / "operator-report.csv")
        .read_text(encoding="utf8")
        .startswith("relative_second,raf_intervals")
    )
    page.locator("#perf-report summary").click()
    page.locator("#arena").scroll_into_view_if_needed()
    page.screenshot(path=str(folder / "telemetry-hud.png"))
    page.locator("#perf-command").fill("/perf")
    page.locator("#perf-command").press("Enter")
    page.locator("#perf-hud[data-level='0']").wait_for(state="attached")
    return dict(
        report=fresh,
        navigation_ready_ms=navigation_ready_ms,
        export_sha256=files,
        screenshot_sha256=digest(folder / "telemetry-hud.png"),
        actual_local_20hz_owner=True,
        three_levels_and_off=True,
        normal_command_roundtrip=True,
        physical_mouse=False,
        physical_monitor=False,
    )


def main(a):
    script = ROOT / "model_viewer_upgrade/p9_workshop.py"
    env = dict(os.environ, PYTHONPATH=str(ROOT) + os.pathsep + str(script.parent))
    env["PYTHONIOENCODING"] = "utf-8"
    args = [
        sys.executable,
        "-u",
        str(script),
        "--port",
        "0",
        "--stop-on-stdin-eof",
        "--p18-dojo",
        str(a.java.resolve()),
        str(a.jar.resolve()),
        digest(a.jar),
        str(a.lib.resolve()),
        str(a.npc.resolve()),
        digest(a.npc),
    ]
    operator = Operator(a.java, a.test_classes, a.jar, a.lib)
    p = subprocess.Popen(
        args, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
        encoding="utf8", errors="replace", env=env
    )
    try:
        line = next((s for s in p.stdout if "Open http://127.0.0.1:" in s), None)
        if not line:
            raise RuntimeError("workshop did not bind a local owner")
        url = re.search(r"Open (http://127[.]0[.]0[.]1:[0-9]+)", line)[1]
        with sync_playwright() as pw:
            b = pw.chromium.launch(
                executable_path=str(a.chromium.resolve()),
                headless=True,
                chromium_sandbox=True,
                args=[
                    "--disable-background-networking",
                    "--disable-component-update",
                    "--use-angle=swiftshader",
                ],
            )
            try:
                page = b.new_page(
                    viewport={"width": 900, "height": 780}, accept_downloads=True
                )
                page.set_default_timeout(2400)
                result = test(page, url, a.folder, a.steady_seconds)
                result["steady_seconds"] = a.steady_seconds
                result["chromium"] = b.version
                (a.folder / "practice-ui-before-operator.json").write_text(
                    json.dumps(result, ensure_ascii=False, indent=2), encoding="utf8"
                )
                result["operator_http"] = operator.verify(b)
            finally:
                b.close()
    finally:
        try:
            p.stdin.close()
            p.wait(timeout=8)
        finally:
            operator.close()
    (a.folder / "browser.json").write_text(
        json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf8"
    )


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    for k in ("java", "jar", "lib", "npc", "chromium", "folder", "test-classes"):
        ap.add_argument("--" + k, required=True, type=Path)
    ap.add_argument("--steady-seconds", type=int, choices=range(61), default=0, metavar="0..60",
                    help="可选持续观察期；默认保留原来的短流程和全部度量")
    main(ap.parse_args())
