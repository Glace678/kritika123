"""【模块职责】一次沙箱 Chromium 实验验证 Java 道场的真实控制、画面与 Web Audio 调度。
【上下游】取显式 JDK/构建/依赖/私有索引，通过正常本机 HTTP 和真实按键生成证据。
【不变量】不联网、不启动游戏、没有实体喇叭或手机；原表只观察，教学 HP 只存在内存。
【修改指南】独立检查画布像素、警报时机与无人轮询时钟，不用 DOM 文案证明物理效果。
"""

import argparse
import io
from PIL import Image
from contextlib import contextmanager
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
from time import monotonic, sleep
from urllib.request import urlopen
from playwright.sync_api import sync_playwright
from p18_dojo_input_cases import (
    button_keyboard, held_delivery_recovery, input_sources, movement_ownership, numeric,
    room_after_ticks, shortcut_ownership, stalled_held_delivery, superseded_stalled_control,
)

ROOT = Path(__file__).resolve().parents[1]


def snapshot_colors(page, path):
    canvas = page.locator("#arena")
    bounds = canvas.bounding_box()
    size = canvas.evaluate("(node) => [node.width, node.height, innerHeight]")
    if bounds is None or bounds["width"] != size[0] or bounds["height"] != size[1]:
        raise ValueError("exact colour evidence requires a visible one-to-one canvas")
    if bounds["y"] < 0 or bounds["y"] + bounds["height"] > size[2]:
        raise ValueError("canvas must be visible before the short warning starts")
    # A locator screenshot scrolls an off-screen canvas and can miss the real warning.
    blob = page.screenshot(clip=bounds, timeout=1500)
    with Image.open(io.BytesIO(blob)) as frame:
        pixels = {rgb: n for n, rgb in frame.convert("RGB").getcolors(frame.width * frame.height)}
    stock = {"gold": (245, 209, 123), "teal": (136, 215, 197), "peach": (230, 177, 141)}
    counts = {k: pixels.get(v, 0) for k, v in stock.items()}
    if not all(counts.values()):
        raise ValueError("the visible canvas screenshot lost a required color")
    with path.open("xb") as output:
        output.write(blob)
    return counts


@contextmanager
def workshop(args):
    script = ROOT / "model_viewer_upgrade" / "p9_workshop.py"
    extra = [
        str(args.java),
        str(args.jar),
        args.jar_sha256,
        str(args.libs),
        str(args.index),
        args.index_sha256,
    ]
    en = dict(os.environ, PYTHONIOENCODING="utf-8", PYTHONPATH=str(ROOT) + os.pathsep + str(script.parent))
    p = subprocess.Popen(
        [sys.executable, "-u", str(script), "--port", "0", "--stop-on-stdin-eof", "--p18-dojo", *extra],
        env=en,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        encoding="utf8",
    )
    try:
        for line in p.stdout:
            hit = re.search(r"Open (http://127[.]0[.]0[.]1:[0-9]+)", line)
            if hit:
                break
        else:
            raise ValueError("practice workshop did not start")
        yield hit.group(1)
    finally:
        p.stdin.close()
        try:
            p.wait(timeout=8)
        except subprocess.TimeoutExpired:
            p.kill()
            p.wait()


def delayed_sound_choice(page):
    button = page.locator("#sound")
    page.evaluate("""() => {
      const proto = (window.AudioContext || window.webkitAudioContext).prototype;
      const original = proto.resume, requests = [];
      window.heldPracticeAudio = {requests, restore: () => { proto.resume = original; }};
      proto.resume = function() {
        // Resume the real device in the click; delay only delivery of its answer.
        const native = original.call(this), gate = Promise.withResolvers();
        requests.push(gate);
        return Promise.all([native, gate.promise]).then(() => undefined);
      };
    }""")
    try:
        button.click()
        button.click()
        count = page.evaluate("heldPracticeAudio.requests.length")
        page.evaluate("heldPracticeAudio.requests.forEach(gate => gate.resolve())")
        page.evaluate("() => new Promise(requestAnimationFrame)")
        # Count only actual device requests, not the number of clicks delivered.
        assert count == 1, f"two clicks issued {count} device resumes instead of cancelling"
        assert button.get_attribute("aria-pressed") == "false"
        status = page.locator("#status").text_content()
        button.click()
        button.click()
        button.click()
        assert page.evaluate("heldPracticeAudio.requests.length") == 3
        page.evaluate("heldPracticeAudio.requests[2].resolve()")
        page.locator('#sound[aria-pressed="true"]').wait_for()
        page.evaluate("heldPracticeAudio.requests[1].reject(new Error('obsolete device reply'))")
        page.evaluate("() => new Promise(requestAnimationFrame)")
        assert button.get_attribute("aria-pressed") == "true"
        assert page.locator("#status").text_content() == status
        button.click()
        assert button.get_attribute("aria-pressed") == "false"
        return {"rapid_on_off_native_resumes": count, "late_failure_preserved_new_choice": True}
    finally:
        page.evaluate("() => { heldPracticeAudio.restore(); delete window.heldPracticeAudio; }")


def live_signals(page, args):
    page.locator("#sound").click()
    assert page.locator("#sound").get_attribute("aria-pressed") == "true"
    page.locator("#level").select_option("70")
    page.locator("#mode").select_option("authored-practice")
    page.locator("#begin").click()
    page.locator('#arena[data-level="70"]').wait_for()
    page.keyboard.down("g")
    try:
        page.locator('#arena[data-rings="1"][data-player-guard="true"]:not([data-chimes="0"])').wait_for()
        colors = snapshot_colors(page, args.png)
        page.locator('#arena[data-last-resolved="guard"]').wait_for()
    finally:
        page.keyboard.up("g")
    hp = int(page.locator("#arena").get_attribute("data-player-hp"))
    page.keyboard.down("ArrowUp")
    try:
        numeric(page, "data-player-z", lambda v: v < -0.05)
    finally:
        page.keyboard.up("ArrowUp")
    value = float(page.locator("#arena").get_attribute("data-player-z"))
    return {
        "guarded_practice_hp": hp,
        "actual_canvas_rgb_pixel_counts_during_warning": colors,
        "keyboard_changed_server_z": value,
        "browser_chimes_scheduled": int(page.locator("#arena").get_attribute("data-chimes")),
    }


def superseded_lesson(page, origin):
    """Hold two real Java replies in the browser fixture. The app, page policy and inputs stay unmodified."""
    endpoint = origin + "/zenith/sparring/control"
    delayed, walks = [], []

    def hold(route):
        data = route.request.post_data_json
        if data["op"] == "lesson" and len(delayed) < 2:
            delayed.append((route, route.fetch()))
            return
        if data["op"] == "walk":
            walks.append(data["op"])
        route.fallback()

    def wait_for_reply(count):
        end = monotonic() + 4
        while len(delayed) < count and monotonic() < end:
            page.wait_for_timeout(20)
        assert len(delayed) >= count, "real Java lesson response did not arrive"

    def release(index):
        route, response = delayed[index]
        delayed[index] = None
        route.fulfill(response=response)
        response.dispose()

    page.route(endpoint, hold)
    try:
        page.locator("#level").select_option("10")
        page.locator("#begin").click()
        wait_for_reply(1)
        page.locator("#level").select_option("40")
        page.locator("#begin").click()
        release(0)
        wait_for_reply(2)
        intermediate = page.locator("#arena").get_attribute("data-level")
        page.locator("#begin").focus()
        page.keyboard.press("d")
        release(1)
        page.locator('#arena[data-level="40"]').wait_for()
        room = room_after_ticks(page, origin)
        result = dict(intermediate_level=intermediate, final_level=room["level"], crossed_walks=len(walks))
        assert intermediate != "10" and int(room["level"]) == 40 and not walks, result
        return result
    finally:
        for index, pending in enumerate(delayed):
            if pending is not None:
                release(index)
        page.unroute(endpoint, hold)


def superseded_stalled_state(page, origin):
    """An obsolete state request should not suspend the new owner's visible clock."""
    endpoint = origin + "/zenith/sparring/state"
    page.locator("#level").select_option("10")
    page.locator("#mode").select_option("stock-observe")
    page.locator("#begin").click()
    page.locator('#arena[data-level="10"]').wait_for()
    stalled, attempts = [], []

    def hold_old_state(route):
        attempts.append(monotonic())
        if not stalled:
            stalled.append(route)
        else:
            route.continue_()

    page.route(endpoint, hold_old_state)
    try:
        limit = monotonic() + 1.5
        while not stalled and monotonic() < limit:
            page.wait_for_timeout(35)
        assert stalled, "old state request was not in flight"
        page.locator("#level").select_option("40")
        page.locator("#begin").click()
        page.locator('#arena[data-level="40"]').wait_for()
        first = int(page.locator("#tick").inner_text().split()[1])
        deadline = monotonic() + 2.5
        tick = first
        while tick < first + 5 and monotonic() < deadline:
            page.wait_for_timeout(40)
            tick = int(page.locator("#tick").inner_text().split()[1])
        return dict(obsolete_state_canceled=bool(stalled[0].request.failure),
                    fresh_visible_clock_advanced=tick >= first + 5,
                    fresh_normal_poll_dispatched=len(attempts) > 1)
    finally:
        if stalled and not stalled[0].request.failure:
            stalled[0].abort("failed")
        page.unroute(endpoint, hold_old_state)


def withdrawn_room(page, origin, owner_empty):
    """Replay the owner's real empty-room response only while observing the live UI withdrawal."""
    assert owner_empty["enabled"] and not owner_empty.get("room")
    state = origin + "/zenith/sparring/state"
    control = origin + "/zenith/sparring/control"
    polls, commands = [], []

    def no_room(route):
        polls.append(True)
        route.fulfill(json=owner_empty)

    def observe(route):
        commands.append(route.request.post_data_json["op"])
        route.fallback()

    page.route(state, no_room)
    page.route(control, observe)
    try:
        deadline = monotonic() + 3
        while len(polls) < 2 and monotonic() < deadline:
            page.wait_for_timeout(25)
        assert len(polls) >= 2
        arena = page.locator("#arena")
        page.locator("#begin").focus()
        page.keyboard.press("d")
        page.wait_for_timeout(180)
        snapshots = arena.evaluate("""canvas => ({
          room: canvas.dataset.level ?? null, hp: canvas.dataset.playerHp ?? null,
          painted: canvas.getContext("2d").getImageData(0, 0, canvas.width, canvas.height)
            .data.some(value => value !== 0)
        })""")
        assert snapshots == {"room": None, "hp": None, "painted": False} and not commands, (snapshots, commands)
        assert page.locator("#hp").inner_text() == "教学 HP · —"
    finally:
        page.unroute(state, no_room)
        page.unroute(control, observe)
    page.locator("#arena[data-level]").wait_for()
    assert page.locator("#arena").get_attribute("data-player-hp") is not None
    return {"owner_withdrawal": snapshots, "commands_while_no_room": len(commands), "owner_reacquired": True}


def stock_and_clock(page, origin):
    page.locator("#level").select_option("40")
    page.locator("#group").select_option("squad")
    page.locator("#mode").select_option("stock-observe")
    page.locator("#begin").click()
    page.locator('#arena[data-level="40"][data-mode="STOCK_OBSERVE"]').wait_for()
    numeric(page, "data-current-tick", lambda v: v >= 20)
    page.locator("#wall").check()
    page.locator('#arena[data-wall="true"]').wait_for()
    snap = page.request.get(origin + "/zenith/sparring/state").json()["room"]
    assert snap["practice_player_hp"] == 100 and len(snap["npcs"]) == 3 and snap["wall"]
    page.goto("about:blank")
    url = origin + "/zenith/sparring/state"
    with urlopen(url, timeout=2) as handle:
        before = json.load(handle)["room"]["tick"]
    start = monotonic()
    sleep(0.39)
    with urlopen(url, timeout=2) as handle:
        after = json.load(handle)["room"]["tick"]
    elapsed = monotonic() - start
    assert after - before >= 4 and after - before <= elapsed * 20 + 2
    return {
        "stock_observation_hp": snap["practice_player_hp"],
        "real_npcs": len(snap["npcs"]),
        "actual_server_wall": snap["wall"],
        "unpolled_interval_seconds": round(elapsed, 3),
        "unpolled_independent_java_ticks": after - before,
    }


def proof(args, origin):
    with sync_playwright() as pw:
        b = pw.chromium.launch(
            executable_path=str(args.chromium),
            chromium_sandbox=True,
            headless=True,
            args=["--disable-background-networking", "--disable-component-update", "--use-angle=swiftshader"],
        )
        try:
            return drive(b, args, origin)
        finally:
            b.close()


def verified_movement(page, origin):
    moves = movement_ownership(page, origin)
    assert moves["alias_opposites_stopped"] and moves["fresh_room_stayed_still"], moves
    assert moves["actual_direction_changes"] == [[-1, 0], [0, 0], [1, 0], [0, 0]], moves
    assert moves["old_key_walks"] == [] and moves["old_pointer_walks"] == [], moves
    return moves


def known_reply_status(page, origin):
    endpoint = origin + "/zenith/sparring/owned-reply-status-check"
    actual = {}
    for status in (400, 408, 429, 503):
        def respond(route):
            route.fulfill(status=status, content_type="application/json", body="null")

        page.route(endpoint, respond)
        try:
            actual[status] = page.evaluate("""async url => {
              const { HeldDelivery, reply } = await import("/zenith/sparring/held_delivery.js");
              const held = new HeldDelivery(), ticket = held.track({op:"guard", on: false});
              try { await reply(url); } catch (error) {
                held.failed(ticket, error.status, 0);
                let retries = 0;
                held.retry(200, () => retries++);
                return {status: error.status ?? null, retries};
              }
              throw Error("HTTP failure was accepted");
            }""", endpoint)
        finally:
            page.unroute(endpoint, respond)
    assert actual == {400: {"status": 400, "retries": 0}, 408: {"status": 408, "retries": 1},
                      429: {"status": 429, "retries": 1}, 503: {"status": 503, "retries": 1}}, actual
    return actual


def held_release_cases(page, origin):
    recovered = held_delivery_recovery(page, origin)
    stalled = stalled_held_delivery(page, origin)
    switched = superseded_stalled_control(page, origin)
    state = superseded_stalled_state(page, origin)
    for result in (recovered, stalled, switched, state):
        assert all(result.values()), result
    return recovered, stalled, switched, state


def drive(browser, args, origin):
    from p18_dojo_sparring_smoke import superseded_owner_report
    page = browser.new_page(viewport={"width": 874, "height": 1160})
    page.set_default_timeout(3700)
    errors = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    page.route(
        "**/*",
        lambda route: route.continue_() if route.request.url.startswith(origin + "/") else route.abort(),
    )
    page.goto(origin + "/zenith/dojo-debug")
    page.locator('a[href="/zenith/sparring/"]').click()
    page.locator("#begin:not([disabled])").wait_for()
    owner_empty = page.request.get(origin + "/zenith/sparring/state").json()
    sound_choice = delayed_sound_choice(page)
    switched = superseded_lesson(page, origin)
    first = live_signals(page, args)
    inputs = input_sources(page, origin)
    assert all(value is True for name, value in inputs.items() if name != "authoritative_x_after_release"), inputs
    moves = verified_movement(page, origin)
    key_buttons = button_keyboard(page, origin)
    assert all(key_buttons.values()), key_buttons
    statuses = known_reply_status(page, origin)
    recovered, stalled, switched_after_stall, state_after_stall = held_release_cases(page, origin)
    report_switch = superseded_owner_report(page, origin)
    assert all(report_switch.values()), report_switch
    shortcuts = shortcut_ownership(page, origin)
    assert all(shortcuts.values()), shortcuts
    withdrawal = withdrawn_room(page, origin, owner_empty)
    # stock_and_clock deliberately leaves the page to verify independent owner ticks.
    second = stock_and_clock(page, origin)
    assert not errors
    return {
        "browser": browser.version,
        "scope": "real loopback Chromium and Java; no physical audio or game",
        **first,
        "input_sources": inputs, "dropped_held_control": recovered,
        "known_http_status_with_null_body": statuses,
        "stalled_held_control": stalled,
        "superseded_stalled_control": switched_after_stall,
        "superseded_stalled_state": state_after_stall,
        "superseded_owner_report": report_switch,
        "movement_ownership": moves,
        "keyboard_buttons": key_buttons, "browser_shortcuts": shortcuts,
        "rapid_lesson_switch": switched,
        "no_live_owner": withdrawal,
        "rapid_sound_choice": sound_choice,
        **second,
        "page_errors": errors,
        "canvas_png_sha256": hashlib.sha256(args.png.read_bytes()).hexdigest(),
    }


def main():
    ap = argparse.ArgumentParser()
    for n in ("chromium", "java", "jar", "libs", "index", "output", "png"):
        ap.add_argument("--" + n, type=Path, required=True)
    for n in ("jar-sha256", "index-sha256"):
        ap.add_argument("--" + n, required=True)
    args = ap.parse_args()
    start = monotonic()
    with workshop(args) as origin:
        result = proof(args, origin)
    result["wall_seconds"] = round(monotonic() - start, 3)
    with args.output.open("x", encoding="utf8") as out:
        out.write(json.dumps(result, indent=2) + "\n")
    print(json.dumps(result))


if __name__ == "__main__":
    main()
