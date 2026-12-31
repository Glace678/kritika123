"""【职责】在真实本机道场用迟到的普通响应验证排队重试被新按键覆盖。
【上下游】已有 p18_dojo_browser_smoke 正常 Edge 和 Java 所有者；仅拦截一次指定请求。
【不变量】真实一次操作不重放、不伪造新状态、不访问原版或外部网络。
【复核】确认实际轮询、延迟回应、按下与最终松开；输出实际松开请求数。
"""
from time import monotonic
from p18_dojo_input_cases import room_after_ticks


def _wait(page, predicate, message, seconds=3):
    deadline = monotonic() + seconds
    while not predicate() and monotonic() < deadline:
        page.wait_for_timeout(25)
    assert predicate(), message


def _release_reply(stalled):
    route, response = stalled.pop()
    route.fulfill(response=response)
    response.dispose()


def _control_handler(events, stalled):
    def control(route):
        data = route.request.post_data_json
        if data["op"] == "guard":
            kind = "on" if data["on"] else "off"
            events.append(kind)
            if kind == "off" and events.count("off") == 1:
                route.abort("failed")
                return
        if data["op"] == "dodge" and not stalled:
            stalled.append((route, route.fetch()))
            return
        route.continue_()
    return control


def superseded_queued_retry(page, origin):
    endpoint = origin + "/zenith/sparring/control"
    state_url = origin + "/zenith/sparring/state"
    page.locator("#mode").select_option("stock-observe")
    page.locator("#begin").click()
    page.locator("#arena").focus()
    room_after_ticks(page, origin)
    events, stalled, polls = [], [], []

    control = _control_handler(events, stalled)

    def poll(route):
        polls.append(monotonic())
        route.continue_()

    page.route(endpoint, control)
    page.route(state_url, poll)
    try:
        page.keyboard.down("g")
        page.locator('#arena[data-player-guard="true"]').wait_for()
        page.keyboard.up("g")
        _wait(page, lambda: events.count("off") == 1, "first release not dispatched")
        page.keyboard.press("q")
        _wait(page, lambda: bool(stalled), "dodge response not held")
        after = monotonic()
        _wait(page, lambda: sum(at > after for at in polls) >= 4
              and monotonic() - after >= .45, "retry could not become queued behind held response")
        assert events.count("off") == 1, "the release retry was not actually held in queue"
        page.keyboard.down("g")  # A new desired state supersedes the waiting retry.
        _release_reply(stalled)
        _wait(page, lambda: events.count("on") == 2, "newer press did not dispatch")
        pressed = room_after_ticks(page, origin, 8)["player_guard"]
        off_count = events.count("off")
        page.keyboard.up("g")
        released = not room_after_ticks(page, origin, 8)["player_guard"]
        return dict(obsolete_release_not_sent=off_count == 1, newer_pressed=pressed,
                    final_released=released, actual_off_before_final=off_count,
                    actual_poll_count=sum(at > after for at in polls))
    finally:
        if stalled:
            _release_reply(stalled)
        page.keyboard.up("g")
        page.unroute(state_url, poll)
        page.unroute(endpoint, control)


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
