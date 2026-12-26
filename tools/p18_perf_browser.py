"""【职责】真实浏览器用真实本机 Java 道场观测 F9、格挡反馈、两种下载；不发到公网。
【上下游】明确选择的本机 Chromium、JVM/包/非玩家资料索引→截图与性能数值摘要。
【不变量】只用显示的控件和内容，不降低 CSP、认证，不记录其他页键入内容。
【修改指南】浏览器画布提交与人眼看到像素不同；不能把软件下的分辨率/功耗当设备验收。
"""

import csv
import argparse, hashlib, json, os, re, subprocess, sys, time
from contextlib import contextmanager
from pathlib import Path
from playwright.sync_api import sync_playwright
from p18_perf_operator_browser import Operator, ReadyPort

ROOT = Path(__file__).resolve().parents[1]
WORKSHOP_READY_SECONDS = 45


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


@contextmanager
def finish_after(cleanup):
    try:
        yield
    except BaseException as primary:
        try:
            cleanup()
        except Exception as secondary:
            primary.add_note(f"Additional cleanup failure: {type(secondary).__name__}: {secondary}")
        raise
    else:
        cleanup()


@contextmanager
def fresh_output(folder):
    folder.mkdir(parents=True, exist_ok=True)
    claim = folder / ".p18-perf-active"
    try:
        claim.touch(exist_ok=False)
    except FileExistsError as active:
        raise FileExistsError(f"Performance output is already claimed; use a fresh folder: {folder}") from active
    with finish_after(claim.unlink):
        reserved = ("browser.json", "browser.json.partial", "practice-ui-before-operator.json",
                    "practice-ui-before-operator.json.partial", "operator-report.json",
                    "operator-report.csv", "telemetry-hud.png")
        for name in reserved:
            if (folder / name).exists():
                raise FileExistsError(f"Preserving existing {name}; use a fresh output folder: {folder}")
        yield


def publish_report(path, report):
    # Publish only a complete JSON document. An interrupted write remains explicitly partial.
    partial = path.with_suffix(path.suffix + ".partial")
    with partial.open("x", encoding="utf8") as stream:
        json.dump(report, stream, ensure_ascii=False, indent=2)
        stream.write("\n")
    partial.replace(path)


def verify_next_lesson(page, previous):
    """The frozen prior export stays available until a new, authoritative report finishes."""
    visible = page.locator("#perf-json")
    prior_text = visible.text_content()
    assert json.loads(prior_text) == previous
    with page.expect_response(lambda reply: reply.url.endswith("/sparring/control")
                              and reply.request.post_data_json.get("op") == "lesson"):
        page.locator("#begin").click()
    page.locator("#arena[data-mode]").wait_for()
    assert visible.text_content() == prior_text
    field = page.locator("#perf-command")
    with page.expect_response(lambda reply: reply.url.endswith("/owner-perf") and reply.ok):
        field.fill("/perf report")
        field.press("Enter")
    page.wait_for_function("old => document.querySelector('#perf-json').textContent !== old", arg=prior_text)
    current = json.loads(visible.text_content())
    assert previous["matched_guard_canvas_samples"] > 0
    assert current["matched_guard_canvas_samples"] == current["accepted_guard_transition_samples"] == 0, (
        "previous room controls appeared in fresh report", current["matched_guard_canvas_samples"],
        current["accepted_guard_transition_samples"])
    assert current["guard_command_ack_p50_ms"] is None
    assert current["guard_ack_state_to_canvas_submit_p50_ms"] is None
    assert current["hud_update_samples"] >= previous["hud_update_samples"]
    return {"old_guard_samples": previous["matched_guard_canvas_samples"],
            "new_guard_samples": current["matched_guard_canvas_samples"],
            "new_guard_acknowledgements": current["accepted_guard_transition_samples"],
            "original_frozen_snapshot_preserved": True, "continuous_hud_samples_preserved": True}


def verify_csv(path, report):
    columns = ["relative_second", "raf_intervals", "dojo_draws", "mean_raf_interval_ms", "mean_draw_cpu_ms"]
    with path.open(encoding="utf8", newline="") as stream:
        reader = csv.DictReader(stream)
        assert reader.fieldnames == columns
        rows = list(reader)
    observed = report["observed_seconds"]
    assert len(rows) == len(observed)
    for row, second in zip(rows, observed):
        for key in columns:
            value = second[key]
            if value is None:
                assert row[key] == ""
            else:
                assert float(row[key]) == value


def open_visible_hud(page, base):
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
        "#arena[data-mode='authored_practice'],#arena[data-mode='AUTHORED_PRACTICE'],"
        "#arena[data-mode='authored-practice']"
    ).first.wait_for()
    for i in range(1, 4):
        page.keyboard.press("F9")
        page.locator("#perf-hud[data-level='" + str(i) + "']").wait_for()
    page.locator("#perf-line").filter(has_text=re.compile(r"RTT [0-9]")).wait_for()
    return navigation_ready_ms


def capture_guard_report(page, steady_seconds):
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
    return fresh


def export_snapshot(page, folder, fresh):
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
    assert payload == fresh
    verify_csv(folder / "operator-report.csv", payload)
    return files


def test(page, base, folder, steady_seconds=0):
    navigation_ready_ms = open_visible_hud(page, base)
    fresh = capture_guard_report(page, steady_seconds)
    files = export_snapshot(page, folder, fresh)
    page.locator("#perf-report summary").click()
    page.locator("#arena").scroll_into_view_if_needed()
    page.screenshot(path=str(folder / "telemetry-hud.png"))
    next_lesson = verify_next_lesson(page, fresh)
    page.locator("#perf-command").fill("/perf")
    page.locator("#perf-command").press("Enter")
    page.locator("#perf-hud[data-level='0']").wait_for(state="attached")
    return dict(
        report=fresh,
        next_lesson=next_lesson,
        navigation_ready_ms=navigation_ready_ms,
        export_sha256=files,
        screenshot_sha256=digest(folder / "telemetry-hud.png"),
        actual_local_20hz_owner=True,
        three_levels_and_off=True,
        normal_command_roundtrip=True,
        physical_mouse=False,
        physical_monitor=False,
    )


def browse(a, url, operator):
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
        with finish_after(b.close):
            page = b.new_page(
                viewport={"width": 900, "height": 780}, accept_downloads=True
            )
            page.set_default_timeout(2400)
            result = test(page, url, a.folder, a.steady_seconds)
            result["steady_seconds"] = a.steady_seconds
            result["chromium"] = b.version
            publish_report(a.folder / "practice-ui-before-operator.json", result)
            result["operator_http"] = operator.verify(b)
    return result


def main(a):
    with fresh_output(a.folder):
        publish_report(a.folder / "browser.json", observe(a))


def observe(a):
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
    with finish_after(operator.close):
        return run_workshop(a, operator, args, env)


def stop_workshop(process):
    process.stdin.close()
    try:
        process.wait(timeout=8)
    except subprocess.TimeoutExpired as stalled:
        process.terminate()
        process.wait(timeout=3)
        raise RuntimeError("the owned workshop did not stop after input closed") from stalled


def run_workshop(a, operator, args, env):
    # A child Java logger writes under its working directory. Keep it out of the caller's checkout.
    process = subprocess.Popen(
        args, cwd=a.folder.resolve(), stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
        encoding="utf8", errors="replace", env=env,
    )
    ready = ReadyPort(process.stdout, r"Open http://127[.]0[.]0[.]1:([0-9]{1,5})(?:\s|/|$)",
                      "the owned workshop")
    with finish_after(ready.joined), finish_after(lambda: stop_workshop(process)):
        port = ready.wait(WORKSHOP_READY_SECONDS)
        return browse(a, "http://127.0.0.1:" + str(port), operator)


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    for k in ("java", "jar", "lib", "npc", "chromium", "folder", "test-classes"):
        ap.add_argument("--" + k, required=True, type=Path)
    ap.add_argument("--steady-seconds", type=int, choices=range(61), default=0, metavar="0..60",
                    help="可选持续观察期；默认保留原来的短流程和全部度量")
    main(ap.parse_args())
