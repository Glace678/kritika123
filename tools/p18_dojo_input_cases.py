"""【职责】现有原生浏览器道场回归的输入用例，没有独立测试入口。
【上下游】以正常键鼠、画面状态和 Java 房间坐标交叉核查；不改写控制请求。
【不变量】不同按键、指针和房间各自负责相应的按下、释放。
【修改指南】保留焦点转移、指针取消、交替房间与独立时间轴断言。
"""
from time import monotonic


def numeric(page, label, condition):
    until = monotonic() + 3.5
    while monotonic() < until:
        value = page.locator("#arena").get_attribute(label)
        if value is not None and condition(float(value)):
            return
        page.wait_for_timeout(40)
    raise ValueError("published canvas attribute did not reach its expected value: " + label)


def room_after_ticks(page, origin, ticks=5):
    def view():
        reply = page.request.get(origin + "/zenith/sparring/state")
        assert reply.ok
        return reply.json()["room"]

    first = view()
    target = first["tick"] + ticks
    deadline = monotonic() + 3
    while monotonic() < deadline:
        page.wait_for_timeout(35)
        room = view()
        if room["tick"] >= target:
            return room
    raise ValueError("Java practice clock did not reach the requested observation tick")


def input_sources(page, origin):
    page.locator("#level").select_option("10")
    page.locator("#mode").select_option("stock-observe")
    page.locator("#begin").click()
    page.locator('#arena[data-level="10"][data-mode="STOCK_OBSERVE"]').wait_for()
    page.keyboard.down("g")
    page.locator('#arena[data-player-guard="true"]').wait_for()
    button = page.locator("#guard")
    button.hover()
    page.mouse.down()
    page.mouse.up()
    key_survived = room_after_ticks(page, origin)["player_guard"]
    page.keyboard.up("g")
    page.locator('#arena[data-player-guard="false"]').wait_for()
    page.mouse.down()
    page.locator('#arena[data-player-guard="true"]').wait_for()
    page.keyboard.down("g")
    page.keyboard.up("g")
    pointer_survived = room_after_ticks(page, origin)["player_guard"]
    page.mouse.up()
    page.locator('#arena[data-player-guard="false"]').wait_for()
    page.locator("#begin").focus()
    page.keyboard.down("g")
    page.locator('#arena[data-player-guard="true"]').wait_for()
    page.locator("#level").focus()
    page.keyboard.up("g")
    guard_released = not room_after_ticks(page, origin)["player_guard"]
    page.locator("#begin").focus()
    start = room_after_ticks(page, origin)["player_position"][0]
    page.keyboard.down("d")
    numeric(page, "data-player-x", lambda x: x > start + 0.1)
    page.locator("#level").focus()
    page.keyboard.up("d")
    first = room_after_ticks(page, origin)["player_position"][0]
    second = room_after_ticks(page, origin)["player_position"][0]
    return dict(key_survived_pointer_up=key_survived, pointer_survived_key_up=pointer_survived,
                guard_released_in_form=guard_released, walk_stopped_in_form=first == second,
                authoritative_x_after_release=[first, second])


def stopped_in_owner(page, origin):
    first = room_after_ticks(page, origin)["player_position"]
    second = room_after_ticks(page, origin)["player_position"]
    return first == second


def mixed_digital_directions(page, origin, walks):
    page.keyboard.down("ArrowLeft")
    room_after_ticks(page, origin)
    page.keyboard.down("a")
    page.keyboard.down("ArrowRight")
    balanced = stopped_in_owner(page, origin)
    page.keyboard.up("ArrowLeft")
    page.keyboard.up("a")
    room_after_ticks(page, origin)
    page.keyboard.up("ArrowRight")
    room_after_ticks(page, origin)
    return balanced, walks.copy()



def movement_ownership(page, origin):
    """Use real browser down/up and real owner positions; observe, never replace, control replies."""
    endpoint = origin + "/zenith/sparring/control"
    walks = []

    def observe(route):
        data = route.request.post_data_json
        if data["op"] == "walk":
            walks.append([data["x"], data["z"]])
        route.continue_()

    def fresh_lesson(trigger):
        with page.expect_response(lambda reply: reply.url == endpoint
                                  and reply.request.post_data_json.get("op") == "lesson"):
            trigger()
        page.locator('#arena[data-level="10"]').wait_for()
        return room_after_ticks(page, origin)

    page.locator("#level").select_option("10")
    page.locator("#mode").select_option("stock-observe")
    page.route(endpoint, observe)
    try:
        fresh_lesson(page.locator("#begin").click)
        balanced, directions = mixed_digital_directions(page, origin, walks)

        page.keyboard.down("a")
        room_after_ticks(page, origin)
        fresh_lesson(page.locator("#begin").click)
        walks.clear()
        page.keyboard.up("a")
        key_stopped = stopped_in_owner(page, origin)
        old_key_requests = walks.copy()

        button = page.locator('[data-walk="1,0"]')
        button.hover()
        page.mouse.down()
        room_after_ticks(page, origin)
        page.locator("#begin").focus()
        fresh_lesson(lambda: page.keyboard.press("Enter"))
        walks.clear()
        page.mouse.up()
        pointer_stopped = stopped_in_owner(page, origin)
        return dict(alias_opposites_stopped=balanced, actual_direction_changes=directions,
                    old_key_walks=old_key_requests, old_pointer_walks=walks.copy(),
                    fresh_room_stayed_still=key_stopped and pointer_stopped)
    finally:
        page.unroute(endpoint, observe)


def reacquire_focused_button(page, origin):
    """Trusted Edge key presses around a simulated missed keyup on window blur; live owner unchanged."""
    button = page.locator("#guard")
    button.focus()
    session = page.context.new_cdp_session(page)
    key = {"key": " ", "code": "Space", "windowsVirtualKeyCode": 32, "nativeVirtualKeyCode": 32}
    try:
        session.send("Input.dispatchKeyEvent", {"type": "rawKeyDown", **key})
        pressed = room_after_ticks(page, origin)["player_guard"]
        # Some hosts lose the keyup while suspended; no fake Java control or server state is used.
        page.evaluate("window.dispatchEvent(new Event('blur'))")
        released = not room_after_ticks(page, origin)["player_guard"]
        session.send("Input.dispatchKeyEvent", {"type": "rawKeyDown", **key})
        reacquired = room_after_ticks(page, origin)["player_guard"]
    finally:
        session.send("Input.dispatchKeyEvent", {"type": "keyUp", **key})
        session.detach()
    return pressed and released and reacquired and not room_after_ticks(page, origin)["player_guard"]


def held_guard_button(page, origin):
    page.locator("#guard").focus()
    page.keyboard.down("Space")
    guarding = room_after_ticks(page, origin)["player_guard"]
    page.keyboard.up("Space")
    return guarding, not room_after_ticks(page, origin)["player_guard"]


def button_keyboard(page, origin):
    """Check ordinary Edge controls, including a separately modeled missing keyup; Java replies stay real."""
    endpoint = origin + "/zenith/sparring/control"
    operations = []

    def record(request):
        if request.url == endpoint and request.method == "POST":
            operations.append(request.post_data_json["op"])

    page.on("request", record)
    try:
        page.locator("#mode").select_option("stock-observe")
        page.locator("#begin").click()
        page.locator('#arena[data-mode="STOCK_OBSERVE"]').wait_for()
        room_after_ticks(page, origin)
        operations.clear()
        guarding, released = held_guard_button(page, origin)
        guard_commands = operations.copy()
        refocused = reacquire_focused_button(page, origin)
        operations.clear()
        page.locator('[data-walk="1,0"]').focus()
        start = room_after_ticks(page, origin)["player_position"][0]
        page.keyboard.down("Enter")
        moved = room_after_ticks(page, origin)["player_position"][0] > start
        page.keyboard.press("Tab")
        page.keyboard.up("Enter")
        released_on_focus_change = stopped_in_owner(page, origin)
        walk_commands = operations.copy()
        operations.clear()
        page.locator("#begin").focus()
        with page.expect_response(lambda response: response.url == endpoint
                                  and response.request.post_data_json["op"] in ("counter", "lesson")):
            page.keyboard.press("Space")
        room_after_ticks(page, origin)
        begin_uses_lesson = operations == ["lesson"]
        operations.clear()
        page.locator("#arena").focus()
        canvas_focused = page.locator("#arena").evaluate("e => document.activeElement === e")
        page.keyboard.press("Space")
        room_after_ticks(page, origin)
        return dict(guard_button_held=guarding, guard_button_released=released,
                    button_after_missed_keyup=refocused,
                    only_guard_commands=guard_commands == ["guard", "guard"],
                    walk_button_held=moved, focus_release_stops=released_on_focus_change,
                    only_start_and_stop_walk=walk_commands == ["walk", "walk"],
                    native_begin_space=begin_uses_lesson, focusable_canvas=canvas_focused,
                    canvas_space_counters_once=operations == ["counter"])
    finally:
        page.remove_listener("request", record)


def shortcut_ownership(page, origin):
    """Browser/UI shortcut chords must not become normal room movement or a counter."""
    endpoint = origin + "/zenith/sparring/control"
    operations = []

    def record(request):
        if request.url == endpoint and request.method == "POST":
            operations.append(request.post_data_json["op"])

    arena = page.locator("#arena")
    arena.focus()
    page.on("request", record)
    try:
        room_after_ticks(page, origin)
        page.keyboard.press("Control+ArrowRight")
        page.keyboard.press("Control+Space")
        hud = page.locator("#perf-hud")
        before_hud = hud.get_attribute("data-level")
        for chord in ("Control+F9", "Shift+F9"):
            page.keyboard.press(chord)
        stayed_at_level = hud.get_attribute("data-level") == before_hud
        stable = stopped_in_owner(page, origin)
        shortcut_ops = operations.copy()
        operations.clear()
        page.keyboard.down("ArrowRight")
        room_after_ticks(page, origin)
        page.keyboard.down("Control")
        page.keyboard.up("ArrowRight")
        page.keyboard.up("Control")
        stopped = stopped_in_owner(page, origin)
        return dict(browser_chords_preserved=not shortcut_ops, modified_f9_not_owned=stayed_at_level,
                    room_still_after_chords=stable,
                    owned_release_with_modifier=stopped and operations == ["walk", "walk"])
    finally:
        page.remove_listener("request", record)


def held_delivery_recovery(page, origin):
    """Drop just one real request per case; all later requests and snapshots reach the Java owner."""
    endpoint = origin + "/zenith/sparring/control"
    page.locator("#mode").select_option("stock-observe")
    page.locator("#begin").click()
    page.locator("#arena").focus()
    room_after_ticks(page, origin)
    rejected = set()
    attempts = {"guard_off": 0, "walk_off": 0, "dodge": 0}

    def lose_once(route):
        kind = held_test_action(route.request.post_data_json)
        if kind:
            attempts[kind] += 1
        if kind and kind not in rejected:
            rejected.add(kind)
            route.abort("failed")
        else:
            route.continue_()

    page.route(endpoint, lose_once)
    try:
        page.keyboard.down("g")
        page.locator('#arena[data-player-guard="true"]').wait_for()
        page.keyboard.up("g")
        guard_up = not room_after_ticks(page, origin, 22)["player_guard"]
        start = room_after_ticks(page, origin)["player_position"][0]
        page.keyboard.down("d")
        numeric(page, "data-player-x", lambda value: value > start + .08)
        page.keyboard.up("d")
        after = room_after_ticks(page, origin, 20)
        final = room_after_ticks(page, origin, 4)
        walk_stopped = after["player_position"] == final["player_position"]
        page.keyboard.press("q")
        room_after_ticks(page, origin, 14)
        recovered_once = attempts["guard_off"] == attempts["walk_off"] == 2
        latest_press_won = newer_guard_after_lost_release(page, origin, rejected, attempts)
        return dict(guard_released=guard_up, movement_stopped=walk_stopped,
                    held_requests_recovered=recovered_once,
                    single_action_not_replayed=attempts["dodge"] == 1,
                    latest_press_won=latest_press_won)
    finally:
        page.unroute(endpoint, lose_once)


def stalled_held_delivery(page, origin):
    """Keep one actual release in-flight until the browser's request budget expires."""
    endpoint = origin + "/zenith/sparring/control"
    page.locator("#mode").select_option("stock-observe")
    page.locator("#begin").click()
    page.locator("#arena").focus()
    room_after_ticks(page, origin)
    stalled, attempts = [], []

    def hold_once(route):
        kind = held_test_action(route.request.post_data_json)
        if kind == "guard_off":
            attempts.append(monotonic())
            if not stalled:
                stalled.append(route)
                return
        route.continue_()

    page.route(endpoint, hold_once)
    try:
        page.keyboard.down("g")
        page.locator('#arena[data-player-guard="true"]').wait_for()
        page.keyboard.up("g")
        deadline = monotonic() + 6.5
        while monotonic() < deadline:
            page.wait_for_timeout(60)
            state = page.request.get(origin + "/zenith/sparring/state")
            assert state.ok
            if len(attempts) == 2 and not state.json()["room"]["player_guard"]:
                break
        recovered = len(attempts) == 2 and not state.json()["room"]["player_guard"]
        canceled = bool(stalled and stalled[0].request.failure)
        ordinary_interval = len(attempts) == 2 and 3.9 <= attempts[1] - attempts[0] <= 6.5
        return dict(stalled_release_recovered=recovered, stalled_request_canceled=canceled,
                    stalled_request_budget_observed=ordinary_interval)
    finally:
        if stalled and not stalled[0].request.failure:
            stalled[0].abort("failed")
        page.unroute(endpoint, hold_once)


def superseded_stalled_control(page, origin):
    """A held release from the old lesson must not queue a new lesson until its deadline."""
    endpoint = origin + "/zenith/sparring/control"
    page.locator("#level").select_option("10")
    page.locator("#mode").select_option("stock-observe")
    page.locator("#begin").click()
    page.locator('#arena[data-level="10"]').wait_for()
    page.locator("#arena").focus()
    stalled, attempts = [], []

    def hold_old_release(route):
        kind = held_test_action(route.request.post_data_json)
        if kind == "guard_off":
            attempts.append(monotonic())
            if not stalled:
                stalled.append(route)
                return
        route.continue_()

    page.route(endpoint, hold_old_release)
    try:
        page.keyboard.down("g")
        page.locator('#arena[data-player-guard="true"]').wait_for()
        page.keyboard.up("g")
        limit = monotonic() + 1.5
        while not stalled and monotonic() < limit:
            page.wait_for_timeout(35)
        assert stalled, "old release was not in flight"
        page.locator("#level").select_option("40")
        start = monotonic()
        page.locator("#begin").click()
        state = wait_for_fresh_lesson(page, origin, start)
        ready = state["level"] == 40
        return dict(superseded_request_canceled=bool(stalled[0].request.failure),
                    fresh_lesson_prompt=ready, old_release_not_replayed=len(attempts) == 1,
                    fresh_lesson_idle=ready and not state["player_guard"])
    finally:
        if stalled and not stalled[0].request.failure:
            stalled[0].abort("failed")
        page.unroute(endpoint, hold_old_release)


def wait_for_fresh_lesson(page, origin, start):
    while True:
        page.wait_for_timeout(35)
        response = page.request.get(origin + "/zenith/sparring/state")
        assert response.ok
        state = response.json()["room"]
        if state["level"] == 40 or monotonic() - start >= 2.5:
            return state


def newer_guard_after_lost_release(page, origin, rejected, attempts):
    before = attempts["guard_off"]
    rejected.discard("guard_off")
    page.keyboard.down("g")
    page.locator('#arena[data-player-guard="true"]').wait_for()
    page.keyboard.up("g")
    page.keyboard.down("g")
    newer_press = room_after_ticks(page, origin, 18)["player_guard"]
    obsolete_release_not_sent = attempts["guard_off"] == before + 1
    page.keyboard.up("g")
    final_release = not room_after_ticks(page, origin, 6)["player_guard"]
    return newer_press and obsolete_release_not_sent and final_release


def held_test_action(data):
    kind = None
    if data["op"] == "guard" and data.get("on") is False:
        kind = "guard_off"
    if data["op"] == "walk" and data.get("x") == 0 and data.get("z") == 0:
        kind = "walk_off"
    if data["op"] == "dodge":
        kind = "dodge"
    return kind
