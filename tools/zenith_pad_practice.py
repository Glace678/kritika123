# 【模块职责】将手柄授权表中的 16 个独立动作请求投影到既有双人练习核；只在观察到生命值下降时产生反馈。
# 【上游入口与下游输出】每步接受一批有序事件和本地第二席输入，交还原始请求、模拟量、实际帧散列和回放字。
# 【线程模型与不变量】60 Hz，单步双席、同一写线程。多动作按序消费。焦点丢失时撤销缓存请求，不重放上一设备动作。
# 【安全修改指南（供人类与轻量 AI 阅读）】不把练习室通用技能位当作原版技能已获准，不向外发包、不读写玩家状态。

from collections import deque
from contextlib import contextmanager
import ctypes as ct
from dataclasses import asdict
from hashlib import sha256

from zenith_duel_axes import world_xyz
from zenith_pad_bot import DefenseCourse
from zenith_pad import Edge, Pad, active
from zenith_pad_style import LiveStyle
from zenith_pad_feedback import ConfirmedFeedback, MAX_DURATION_MS, compose_feedback
from zenith_physics import integer
from zenith_physics_duel import SIZE, configure, controls, decode
from zenith_practice_tape import TICKS

SKILL = 1
DODGE = 2
PARRY = 4
REQUESTS = {"parry": PARRY, "dodge": DODGE, "attack": SKILL, "lift": SKILL, "skill": SKILL}
CAPACITY = 64
RESTART = object()


def point_at(actors):
    if actors[1]["fields"]["hp"] <= 0:
        return None
    origin = world_xyz(actors[0]["position"])
    target = world_xyz(actors[1]["position"])
    return tuple(end - start for end, start in zip(target, origin, strict=True))


def component(axis):
    if abs(axis) < .25:
        return 0
    if axis < 0:
        return -1
    return 1


def swapping_inputs(state, events):
    # 同一帧左右换页时，两个单轴上报之间的瞬时全零不能把技能按成普通攻击。
    # 先做纯扳机预读，仍按原事件顺序进行按下归属与弹起。
    current = state.copy()
    prior = {key for key, down in state.items() if down}
    gap = []
    conflicts = set()
    for index, event in enumerate(events):
        if not isinstance(event, (list, tuple)) or len(event) != 3:
            continue
        kind, key, value = event
        if kind == "button" and value and prior and not any(current.values()):
            gap.append(index)
        if kind != "axis" or key not in ("lt", "rt"):
            continue
        current[key] = active(integer(value, 0, 32767), current[key])
        pressed = {side for side, down in current.items() if down}
        if pressed:
            if len(prior | pressed) > 1:
                conflicts.update(gap)
            prior = pressed
            gap.clear()
    return conflicts


def update(pad, event, *, swapping=False):
    if not isinstance(event, (list, tuple)) or not event:
        raise ValueError("expected one controller event")
    kind = event[0]
    if kind == "focus" and len(event) == 2:
        return pad.focus(event[1])
    if kind == "button" and len(event) == 3:
        return pad.button(event[1], event[2], swapping=swapping)
    if kind == "axis" and len(event) == 3:
        pad.axis(event[1], event[2])
        return ()
    raise ValueError("unknown controller event")


class Seat:
    def __init__(self, skills, shoulder=False):
        self.pad = Pad(skills)
        self.queue = deque()
        self.shoulder = shoulder
        self.parry_held = True
        self.parry_edge = None

    def shoulder_actions(self, down):
        if type(down) is not bool:
            raise ValueError("invalid right shoulder state")
        if not down:
            self.parry_held = False
            edge, self.parry_edge = self.parry_edge, None
            return (edge.end("up"),) if edge is not None else ()
        fresh = not self.parry_held
        self.parry_held = True
        if not fresh or not self.pad.enabled or not self.pad.armed:
            return ()
        self.pad.serial += 1
        self.parry_edge = Edge(self.pad.serial, "rb", "parry", 0, 0, "down")
        return (self.parry_edge,)

    def actions(self, event, swapping):
        if self.shoulder and len(event) == 2 and event[0] == "parry":
            return self.shoulder_actions(event[1])
        actions = update(self.pad, event, swapping=swapping)
        if self.shoulder and event == ("focus", False):
            self.parry_held = True
            if self.parry_edge is not None:
                actions += (self.parry_edge.end("cancel"),)
                self.parry_edge = None
        return actions

    def collect(self, events):
        if not isinstance(events, (tuple, list)):
            raise ValueError("expected an ordered controller batch")
        with self.pad.batch():
            return self.dispatch(events, swapping_inputs(self.pad.latched, events))

    def dispatch(self, events, conflicts):
        edges = []
        discarded = []
        for index, event in enumerate(events):
            actions = self.actions(event, index in conflicts)
            if not self.pad.enabled:
                discarded.extend(edge.serial for edge in self.queue)
                self.queue.clear()
            for edge in actions:
                edges.append(asdict(edge))
                self.offer(edge)
        return edges, discarded

    def offer(self, edge):
        if edge.phase != "down" or edge.action not in REQUESTS:
            return
        if len(self.queue) >= CAPACITY:
            raise ValueError("too many pending actions; stop rather than overwrite")
        self.queue.append(edge)

    def take(self, target, events):
        edges, discarded = self.collect(events)
        view = self.pad.sample(target)
        serial, buttons = None, 0
        if self.queue:
            current = self.queue.popleft()
            serial = current.serial
            buttons = REQUESTS[current.action]
        sample = controls(component(view.x), component(view.z), buttons, 0, 0)
        result = dict(view=asdict(view), events=edges, pending=len(self.queue), projected_request=serial,
                      cancelled_inputs=discarded, armed=self.pad.armed)
        return sample, result


@contextmanager
def room(native, seats):
    configure(native)
    handle = native.kpu_duel_create(*seats, 0)
    if not handle:
        raise RuntimeError("cannot create a local practice room")
    try:
        yield handle
    finally:
        native.kpu_duel_release(handle)


def snapshot(native, handle, tick):
    data = (ct.c_uint8 * SIZE)()
    if native.kpu_duel_history(handle, tick, data, SIZE) != SIZE:
        raise RuntimeError("missing authoritative practice frame")
    raw = bytes(data)
    parsed = decode(raw)
    if parsed["tick"] != tick:
        raise RuntimeError("practice frame sequence changed")
    return parsed, sha256(raw).hexdigest()


class FeedbackTrack:
    def __init__(self, settings):
        self.settings = settings
        self.history = deque()

    def observe(self, prior, current):
        now = current["tick"] * 1000 // 60
        while self.history and now - self.history[0].at_ms >= MAX_DURATION_MS:
            self.history.popleft()
        kinds = []
        for index, kind in enumerate(("receive", "hit")):
            before = prior["actors"][index]["fields"]["hp"]
            after = current["actors"][index]["fields"]["hp"]
            if before > after:
                kinds.append(kind)
                self.history.append(ConfirmedFeedback(kind, now))
        effect = compose_feedback(self.settings, self.history, now)
        return dict(confirmed=kinds, requested_motors=effect._asdict())


def take_opponent(opponent, actors, batch, report):
    if opponent is None:
        return integer(batch, 0, 2**32 - 1)
    word, other_report = opponent.take(point_at(actors[::-1]), batch)
    report["opponent"] = other_report
    return word


def live_rumble(rumble, feedback, seat, batch, report):
    if rumble is None:
        return
    if any(event[0] == "focus" and not event[1] for event in batch) or not seat.pad.enabled:
        feedback.history.clear()
        rumble.frame(None)
    else:
        rumble.frame(report["feedback"]["requested_motors"])


def practice_opponent(bot, opponent, previous, pad, tick, word, other, report):
    if bot is None:
        return take_opponent(opponent, previous["actors"], other, report)
    if isinstance(bot, DefenseCourse):
        return bot.choose_frame(tick, previous, pad, report, word, other)
    return bot.choose(tick, previous, pad.enabled or tick == 1)


def present_frame(previous, current, seat, opponent, batch, tick, bot, sound, style, camera, observer):
    if sound is not None:
        enabled = seat.pad.enabled and (opponent is None or opponent.pad.enabled)
        blurred = any(event[0] == "focus" and not event[1] for event in batch)
        if bot is None and camera is None:
            sound.frame(previous, current, enabled and not blurred)
    if style is not None:
        style.frame(previous, current)
    if camera is not None:
        camera.frame(previous, current)
    if observer is not None:
        observer(current)
    if sound is not None and (bot is not None or camera is not None):
        warning = bot is not None and bot.visible_tick == tick
        sound.frame(previous, current, enabled and not blurred, warning=warning, camera=camera)


def play(
    native, handle, seat, sources, feedback, rumble=None, observer=None, *,
    opponent=None, sound=None, complete=False, camera=None, style=None, bot=None, probe=None, prefix=None
):
    accept_defense = getattr(bot, "accepted", None)
    checkpoint = prefix
    if checkpoint is None:
        checkpoint = snapshot(native, handle, 0)
    previous, _ = checkpoint
    observations = []
    frames = []
    digests = []
    restarting = False
    for tick, (batch, other) in enumerate(sources, previous["tick"] + 1):
        if batch is RESTART:
            restarting = True
            break
        integer(tick, 1, TICKS if complete else 3600)
        word, report = seat.take(point_at(previous["actors"]), batch)
        other_word = practice_opponent(bot, opponent, previous, seat.pad, tick, word, other, report)
        if not native.kpu_duel_step(handle, word, other_word):
            raise ValueError(f"practice rejected frame {tick}")
        current, digest = snapshot(native, handle, tick)
        if probe is not None:
            current["strikeProbe"] = probe.read(handle, previous, current)
            if current["strikeProbe"]:
                report["strikeProbe"] = current["strikeProbe"]
        if accept_defense is not None:
            accept_defense(previous, current)
        report["tick"] = tick
        if feedback:
            report["feedback"] = feedback.observe(previous, current)
        live_rumble(rumble, feedback, seat, batch, report)
        present_frame(previous, current, seat, opponent, batch, tick, bot, sound, style, camera, observer)
        observations.append(report)
        digests.append(digest)
        frames.append([word, other_word])
        previous = current
    if not frames and prefix is None:
        raise ValueError("empty practice stream")
    result = dict(frames=frames, sha256_by_tick=digests, observations=observations, last=previous)
    if style is not None:
        if style.disabled_reason is not None:
            result["liveStyleDisabledReason"] = style.disabled_reason
        else:
            result["liveStyle"] = style.report()
    return result, restarting


def restart_report(data, bot, ghost_retry, rounds, archived, seats):
    from zenith_round_replay import SCHEMA, capture_round

    if isinstance(bot, DefenseCourse):
        data["discardedDefenseTicks"] = rounds
    elif ghost_retry:
        data["discardedGhostTicks"] = rounds
    else:
        data["discardedRounds"] = rounds
        data["roundReplay"] = dict(schema=SCHEMA, uids=seats, rounds=[*archived, capture_round(data)])


def finish_discarded_round(data, bot, ghost_retry, rounds, archived, sound, rumble, camera):
    from zenith_round_replay import capture_round

    if isinstance(bot, DefenseCourse):
        bot.clear_round()
    if isinstance(bot, DefenseCourse) or ghost_retry:
        rounds.append(len(data["frames"]))
    else:
        archived.append(capture_round(data))
        rounds.append(dict(ticks=len(data["frames"]), last=data["last"],
                           sha256=data["sha256_by_tick"][-1]))
    if sound is not None:
        sound.reset()
    if rumble is not None:
        rumble.stop()
    if camera is not None:
        camera.restart()


def practice(
    api, seats, skills, sources, config=None, rumble=None, observer=None, *,
    opponent_skills=None, sound=None, complete=False, camera=None, restart=False, style_view=None, bot=None,
    shoulder=False, probe=None, ghost_retry=False
):
    rounds = []
    archived = []
    source = iter(sources)
    while True:
        participant = Seat(skills, shoulder)
        opponent = Seat(opponent_skills, shoulder) if opponent_skills is not None else None
        feedback = FeedbackTrack(config) if config else None
        style = LiveStyle(style_view) if style_view is not None else None
        if rumble is not None and feedback is None:
            raise ValueError("live rumble requires a feedback configuration")
        with room(api.library, seats) as handle:
            data, restarting = play(api.library, handle, participant, source, feedback, rumble, observer,
                                    opponent=opponent, sound=sound, complete=complete, camera=camera,
                                    style=style, bot=bot, probe=probe)
        if not restarting:
            break
        if not restart or complete:
            raise ValueError("unexpected restart in this room mode")
        finish_discarded_round(data, bot, ghost_retry, rounds, archived, sound, rumble, camera)
    if restart:
        restart_report(data, bot, ghost_retry, rounds, archived, seats)
    if bot is not None:
        bot.cancel()
        data["opponentPolicy"] = bot.report()
    if opponent is not None:
        data["opponent_bindings"] = opponent.pad.skills
        data["opponent_cancelled_at_end"] = [asdict(e) for e in opponent.pad.focus(False)]
        data["opponent_unprojected_at_end"] = [e.serial for e in opponent.queue]
    pad = participant.pad
    ending = [asdict(e) for e in pad.focus(False)]
    pending = [e.serial for e in participant.queue]
    data.update(uids=seats, backend="scalar", tick_hz=60, record=min(len(data["frames"]), 600),
                cancelled_at_end=ending, unprojected_at_end=pending, simultaneous_trigger_rejections=pad.conflicts,
                inactive_rejections=pad.suppressed, controller_bindings=pad.skills,
                unbound_rejections=pad.unbound,
                formal_acceptance=False, direct_hardware_feedback=False,
                scope="local practice only; 16 requests, generic drill actions, no game or network authority")
    return data
