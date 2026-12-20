# 【模块职责】将标准手柄事件送入现有双人练习入口，每帧保留原始请求、消费序号和与普通 duel 互通的输入。
# 【上游入口与下游输出】pad 子命令，显式选择本地回放或一至两台 SDL2 设备。只新建用户指定结果文件。
# 【线程模型与不变量】独立进程单线程，每个事件按序投递。热拔出、错误设备、超限或失步时退出，不猜下一席。
# 【安全修改指南（供人类与轻量 AI 阅读）】不要注入系统按键。记录动作不代表游戏授权，练习反馈不控制硬件。

from contextlib import contextmanager, nullcontext
from hashlib import sha256
import json
from pathlib import Path
import sys
import time

from zenith_pad import bindings
from zenith_pad_audio import live_audio
from zenith_pad_bot import DefenseCourse, PracticeBot, TacticalBot
from zenith_pad_camera import live_camera
from zenith_pad_ghost import load_ghost, load_round_ghost
from zenith_pad_mount import LEFT_STICK, MountLean
from zenith_pad_frame_data import FrameData
from zenith_pad_feedback import MAX_CONFIG_BYTES, load_feedback, parse_feedback
from zenith_dojo_view import relative_cast_bounds
from zenith_linux_volume import loose_bytes
from zenith_pad_page import select_page
from zenith_pad_practice import RESTART, practice
from zenith_pad_rumble import rumble_output
from zenith_pad_sdl import START, Disconnected, open_device, poll_devices, runtime
from zenith_pad_strike_probe import StrikeProbe
from zenith_pad_window import arena_output, capture_seats, screen
from zenith_physics import bind, integer
from zenith_physics_duel import owners
from zenith_practice_ladder import accepted_match, validate as validate_tape
from zenith_practice_tape import TICKS


def unique(pairs):
    fields = dict(pairs)
    if len(fields) != len(pairs):
        raise ValueError("ambiguous field")
    return fields


def invalid(_):
    raise ValueError("non-finite JSON")


def read(path, limit, digest=None):
    if path.is_symlink() or not path.is_file() or path.stat().st_size > limit:
        raise ValueError("use a bounded regular input file")
    with path.open("rb") as stream:
        raw = stream.read(limit + 1)
    if len(raw) > limit:
        raise ValueError("input grew during reading")
    if digest is not None and digest != sha256(raw).hexdigest():
        raise ValueError("catalog digest mismatch")
    return json.loads(raw.decode("utf-8"), object_pairs_hook=unique, parse_constant=invalid)


def rows(data):
    if not isinstance(data, list) or not 1 <= len(data) <= 3600:
        raise ValueError("expected 1 to 3600 frame groups")
    total = 0
    for row in data:
        if not isinstance(row, dict) or row.keys() != {"events", "second"}:
            raise ValueError("each frame requires events and second")
        batch = row["events"]
        if not isinstance(batch, list) or len(batch) > 4096:
            raise ValueError("overlong batch")
        total += len(batch)
        if total > 50000:
            raise ValueError("recording limit reached")
        yield batch, integer(row["second"], 0, 2**32 - 1)


def start_seats(devices, window):
    poll_devices(devices, window)
    return tuple(device.state(window) for device in devices)


class StartEdges:
    def __init__(self, devices):
        self.held = [True] * len(devices)
        for device in devices:
            device.restart_enabled = True

    def filter(self, batches):
        fresh = False
        cleaned = []
        for seat, batch in enumerate(batches):
            reset = any(event == ("focus", False) for event in batch)
            if reset:
                self.held[seat] = True
            commands = []
            for event in batch:
                if event[0] == "restart":
                    down = event[1]
                    fresh |= down and not self.held[seat] and not reset
                    self.held[seat] = down
                else:
                    commands.append(event)
            cleaned.append(commands)
        return tuple(cleaned), fresh


def course_neutral_epoch(device, window, descriptor):
    epoch = window.focus_epoch
    if "stopped" in descriptor or not window.focused() or window.last_focus_gained_epoch != epoch:
        return None
    try:
        state = device.state(window)
    except Disconnected:
        descriptor["stopped"] = "controller-disconnected-or-remapped"
        return None
    if state[-1] == ("focus", True) and not any(event[-1] for event in state[1:-1]):
        # Start 没启用绑定时仍检查实际按住；不能将新课误判为闲置。
        start = device.lib.SDL_GameControllerGetButton(device.handle, START)
        if not start and window.focused():
            return epoch
    return None


def released_branch_controls(devices, window, restart, descriptor):
    try:
        batches, _ = restart.filter(tuple(seat.state(window) for seat in devices))
    except Disconnected:
        descriptor["stopped"] = "controller-disconnected-or-remapped"
        return None
    if any(event[-1] for batch in batches for event in batch[1:-1]) or any(restart.held):
        return None
    return batches


def branch_interrupted(branch, window, descriptor):
    if not branch or (not window.focus_lost and window.focused() and "stopped" not in descriptor):
        return False
    descriptor.setdefault("stopped", "branch-focus-lost")
    return True


def start_branch(descriptor, branch, fresh, index):
    if not branch or not fresh or index < branch or "branchTriggered" in descriptor:
        return False
    descriptor["branchTriggered"] = True
    return True


def scheduled_frames(ticks):
    start = time.perf_counter_ns()
    for index in range(ticks):
        scheduled = start + index * 1_000_000_000 // 60
        remaining = scheduled - time.perf_counter_ns()
        if remaining > 0:
            time.sleep(remaining / 1e9)
        if time.perf_counter_ns() - scheduled > 250_000_000:
            raise RuntimeError("practice clock overrun")
        yield index


def live(device, ticks, window, descriptor, arena=False, *, opponent=None):
    devices = (device, opponent) if opponent is not None else (device,)
    mount_switch = getattr(window, "mount_switch", None)
    branch = descriptor.get("branchOnStart")
    restart = StartEdges(devices) if descriptor.get("restartOnStart") or branch else None
    handoff = False
    if descriptor.get("parryShoulder", False):
        for seat in devices:
            seat.parry_enabled = True
    initial = start_seats(devices, window)
    complete = descriptor.get("complete_local_match", False)
    total = 0
    for index in scheduled_frames(ticks):
        changes = capture_seats(window, devices, descriptor)
        if complete and (window.focus_lost or not window.focused() or "stopped" in descriptor):
            raise ValueError("local practice interrupted: no tape or score")
        batches = tuple(fresh + change for fresh, change in zip(initial, changes, strict=True))
        if "stopped" in descriptor:
            batches = changes
        if not arena and index % 15 == 0:
            window.tick(index + 1, ticks)
        initial = tuple([] for _ in devices)
        total += sum(map(len, batches))
        if total > 50000 or any(len(batch) > 4096 for batch in batches):
            raise ValueError("live recording limit reached")
        if mount_switch is not None:
            focused = window.focused() and not window.focus_lost and "stopped" not in descriptor
            down = focused and bool(device.lib.SDL_GameControllerGetButton(device.handle, LEFT_STICK))
            mount_switch.toggle_button(down, focused)
        if branch_interrupted(branch, window, descriptor):
            break
        if handoff:
            batches = released_branch_controls(devices, window, restart, descriptor)
            if batches is None:
                continue
            handoff = False
        if restart is not None:
            batches, fresh = restart.filter(batches)
            if start_branch(descriptor, branch, fresh, index):
                handoff = True
                yield RESTART, 0
                continue
            if not branch and fresh and index and window.focused() and "stopped" not in descriptor:
                batches, _ = restart.filter(tuple(seat.state(window) for seat in devices))
                if hasattr(window, "frame_data"):
                    window.frame_data.clear()
                if mount_switch is not None:
                    mount_switch.toggle_button(False, False)
                yield RESTART, 0
        other = batches[1] if opponent is not None else 0
        if descriptor.get("defenseCourse"):
            other = course_neutral_epoch(device, window, descriptor)
            if "stopped" in descriptor:
                batches = ([("focus", False)],)
        yield batches[0], other
        if "stopped" in descriptor:
            break


def present_rate(args):
    setting = getattr(args, "arena_present_hz", None)
    if setting in (None, 60):
        return 60
    conflict = ("save_tape", "judge_jar", "fork_tape", "branch_on_start")
    warnings = ("defense_course", "practice_bot", "restart_on_start")
    if (args.input is not None or not args.arena or args.device is None
            or any(getattr(args, name, None) is not None for name in conflict)
            or any(getattr(args, name, False) for name in warnings)):
        raise ValueError("--arena-present-hz 30 requires ordinary unranked practice without bot warnings")
    return setting


def set_overlays(args, view, window, descriptor):
    if present_rate(args) == 30:
        view.present_hz = 30
        descriptor["arenaPresentHz"] = 30
    if getattr(args, "show_mount_lean", False):
        view.mount = MountLean()
        descriptor["mountLean"] = "first-party sled visualization only"
    if getattr(args, "mount_switch", False):
        view.mount = MountLean(toggle=True)
        window.mount_switch = view.mount
        descriptor["mountLean"] = "first-party sled visualization, toggle with Player 1 left stick"
    if getattr(args, "frame_data", False):
        view.frame_data = FrameData()
        window.frame_data = view.frame_data
        descriptor["frameData"] = dict(hz=60, rollingDamageSeconds=60, skill="native local skill")


def ground_cue_scope(slopes):
    if slopes:
        return "authored floor or one slope up to 25 degrees; warning timing, not attack range"
    return "authored floor warning timing, not attack range"


def attach_practice_bot(args, window, view, native, descriptor, mounted):
    if getattr(args, "defense_course", False):
        bot = DefenseCourse(window)
    elif getattr(args, "practice_tactics", False):
        bot = TacticalBot(window)
    elif getattr(args, "practice_bot", False):
        bot = PracticeBot(window, getattr(args, "adaptive_bot", False))
    else:
        return None
    view.bot = bot
    if getattr(args, "defense_ground", False):
        view.ground_cue = True
        view.ground_cue_slopes = getattr(args, "defense_ground_slopes", False)
        descriptor["defenseGround"] = ground_cue_scope(view.ground_cue_slopes)
        view.ground_cue_patch = getattr(args, "defense_ground_patch", None)
        if view.ground_cue_patch is not None:
            descriptor["defenseGround"] = "connected authored pair; warning timing, not attack range"
            descriptor["defenseGroundFaces"] = view.ground_cue_patch
    attach_warning_bounds(native, view, descriptor, mounted)
    return bot


def camera_metadata(descriptor, camera, wire, hit_spring):
    descriptor["dualFocusSceneSha256"] = camera[1]
    if hit_spring:
        descriptor["cameraHitSpring"] = "confirmed hits alter native orbit before collision"
    if wire:
        descriptor["cameraSceneWire"] = "authored x-ray reference; native actor-anchor occlusion"
    if camera[2]:
        descriptor["cameraHudSafeArea"] = True
    if camera[3]:
        descriptor["cameraMsdf"] = "local native RGB distance field"


def live_descriptor(args, version, complete):
    descriptor = {"source": "sdl2", "version": version, "controller_only": True}
    if getattr(args, "parry_shoulder", False) or getattr(args, "defense_course", False):
        descriptor["parryShoulder"] = True
    if getattr(args, "defense_course", False):
        descriptor["defenseCourse"] = True
    if complete:
        descriptor["complete_local_match"] = True
    if getattr(args, "restart_on_start", False):
        descriptor["restartOnStart"] = True
    branch = getattr(args, "branch_on_start", None)
    if branch is not None:
        descriptor["branchOnStart"] = branch
    return descriptor


def ghost_events(ghost, events, window, descriptor):
    if descriptor.get("restartOnStart"):
        return ghost.retries(events, window, descriptor, RESTART)
    return ghost.play(events, window, descriptor)


def arena_window_size(args, complete):
    raw = getattr(args, "arena_size", None)
    if raw is None:
        return None
    if complete or args.input is not None or not args.arena or args.device is None:
        raise ValueError("--arena-size needs ordinary local --device --arena")
    width, sep, height = raw.partition("x")
    values = (width, height)
    if not sep or not all(3 <= len(value) <= 4 and value.isascii() and value.isdigit() for value in values):
        raise ValueError("--arena-size requires WIDTHxHEIGHT")
    return integer(int(width), 640, 1920), integer(int(height), 360, 1200)


def show_ghost(ghost, view, descriptor):
    details = dict(tapeSha256=ghost.tape_sha, nativeHistorySha256=ghost.history_sha, seat=2, ranked=False)
    if ghost.round_index is not None:
        details["round"] = ghost.round_index
        details["roundExportSha256"] = details.pop("tapeSha256")
    if ghost.guide:
        view.ghost_guide = ghost.guide
        details["guide"] = "seat-1 native history; display only"
    descriptor["ghost"] = details


@contextmanager
def select(args, feedback=None, audio_options=None, native=None, ghost=None):
    wants_rumble = getattr(args, "rumble", False)
    wants_arena = getattr(args, "arena", False)
    complete = getattr(args, "save_tape", None) is not None
    arena_size = arena_window_size(args, complete)
    if wants_rumble and (args.input is not None or feedback is None):
        raise ValueError("--rumble requires --device and an explicit feedback configuration")
    if args.input is not None:
        if wants_arena:
            raise ValueError("--arena requires --device")
        if args.ticks is not None:
            raise ValueError("--ticks applies only to --device")
        digest = getattr(args, "input_sha256", None)
        events = rows(read(args.input, 8 << 20, digest))
        yield events, {"source": "controller-event-replay"}, None, None, None, None, None, None
        return
    ticks = integer(args.ticks, 1, TICKS if complete else 3600)
    with (runtime() as (lib, version), screen(lib, wants_arena, arena_size) as window,
          open_device(lib, args.device) as device):
        descriptor = live_descriptor(args, version, complete)
        if arena_size is not None:
            descriptor["arenaWindowRequest"] = list(arena_size)
        opponent_index = getattr(args, "opponent_device", None)
        if opponent_index == args.device:
            raise ValueError("choose two different SDL controller indices")
        second = open_device(lib, opponent_index) if opponent_index is not None else nullcontext(None)
        target = rumble_output(device, window) if wants_rumble else nullcontext(None)
        display = arena_output(window) if wants_arena else nullcontext(None)
        audio = live_audio(lib, audio_options, descriptor) if audio_options else nullcontext(None)
        with second as opponent, target as rumble, display as view, audio as sound:
            set_overlays(args, view, window, descriptor)
            observer = view.draw if view is not None else None
            if opponent is not None:
                descriptor["local_controller_seats"] = 2
            events = live(device, ticks, window, descriptor, wants_arena, opponent=opponent)
            if ghost is not None:
                show_ghost(ghost, view, descriptor)
                events = ghost_events(ghost, events, window, descriptor)
            camera = camera_config(args)
            wire = getattr(args, "camera_scene_wire", False)
            hit_spring = getattr(args, "camera_hit_spring", False)
            camera_scope = (live_camera(view, native, camera, ticks, wire, hit_spring)
                            if camera else nullcontext(None))
            with camera_scope as mounted:
                if mounted is not None:
                    camera_metadata(descriptor, camera, wire, hit_spring)
                    observer = None
                style_view = view if getattr(args, "live_style", False) else None
                bot = attach_practice_bot(args, window, view, native, descriptor, mounted)
                yield events, descriptor, rumble, observer, sound, mounted, style_view, bot
        if wants_arena:
            descriptor["display"] = "SDL2 software local arena"
        if rumble is not None:
            descriptor["rumble"] = rumble.report()


def attach_warning_bounds(api, view, descriptor, mounted):
    projection = "isometric" if mounted is None else "checked-native-perspective"
    try:
        limits = relative_cast_bounds(api.library)
    except ValueError:
        return
    if limits is not None:
        view.warning_bounds = limits
        descriptor["warningBounds"] = dict(radius=limits[0], halfHeight=limits[1], projection=projection)


def validate_msdf(args):
    if not getattr(args, "camera_msdf", False):
        return
    if not getattr(args, "camera_hud_safe", False) or camera_config(args) is None:
        raise ValueError("camera MSDF requires the pinned local camera and --camera-hud-safe")
    conflicts = ("save_tape", "judge_jar", "fork_tape", "fork_tape_sha256", "fork_accepted_sha256", "fork_tick")
    if any(getattr(args, name, None) is not None for name in conflicts):
        raise ValueError("camera MSDF is only available for ordinary unrated local practice")


def load_profile(args):
    present_rate(args)
    validate_msdf(args)
    profile = read(args.profile, 4096)
    if not isinstance(profile, dict) or "uids" not in profile:
        raise ValueError("missing seats")
    people = owners(profile)
    if (args.catalog is None) != (args.catalog_sha256 is None):
        raise ValueError("--catalog and --catalog-sha256 must be paired")
    if args.catalog is not None:
        data = read(args.catalog, 128 << 10, args.catalog_sha256)
        skills, info = select_page(profile, data, args.catalog_sha256)
        return people, skills, info
    if profile.keys() != {"uids", "skills"}:
        raise ValueError("provide only uids and skills in the direct profile")
    return people, bindings(profile["skills"]), {"source": "explicit-local-bindings"}


def settings(args):
    root = getattr(args, "feedback_root", None)
    if root is not None:
        if args.feedback is not None:
            raise ValueError("choose exactly one feedback configuration")
        data = loose_bytes(root, "Common/Database/GamepadInfo.xml", MAX_CONFIG_BYTES)
        return parse_feedback(data)
    if args.feedback is not None:
        return load_feedback(args.feedback)
    return None


def opponent_profile(args):
    index = getattr(args, "opponent_device", None)
    path = getattr(args, "opponent_bindings", None)
    if index is None and path is None:
        return None
    if args.input is not None or index is None or path is None:
        raise ValueError("two local controllers require --device, --opponent-device and --opponent-bindings")
    return bindings(read(path, 4096))


def audio_config(args):
    options = tuple(getattr(args, name, None) for name in ("audio_mixer", "audio_mixer_sha256", "audio_device"))
    pair = getattr(args, "audio_spatial_pair", False)
    occlusion = getattr(args, "audio_authored_occlusion", False)
    reflection = getattr(args, "audio_reflection_face", None)
    if reflection is not None and (not pair or camera_config(args) is None or not 0 <= reflection < 4096):
        raise ValueError("audio reflection requires paired audio and a pinned authored camera face index")
    if occlusion and (not pair or camera_config(args) is None):
        raise ValueError("authored audio occlusion requires paired audio and a pinned camera scene")
    if not pair and all(option is None for option in options):
        return None
    if args.input is not None or any(option is None for option in options):
        raise ValueError("live audio requires --device, --audio-device, --audio-mixer and --audio-mixer-sha256")
    return (*options, pair, occlusion, reflection)


def complete_match(args, opponent):
    destination = getattr(args, "save_tape", None)
    judge = getattr(args, "judge_jar", None)
    if destination is None and judge is None:
        return False
    if destination is None or judge is None or opponent is None or args.ticks != TICKS:
        raise ValueError("local tape requires two live controllers, --ticks 5400, --save-tape and --judge-jar")
    validate_tape(args)
    return True


def camera_config(args):
    scene = getattr(args, "camera_scene", None)
    digest = getattr(args, "camera_scene_sha256", None)
    effect = any(getattr(args, option, False) for option in
                 ("camera_scene_wire", "camera_hit_spring", "camera_hud_safe"))
    if scene is None and digest is None and not effect:
        return None
    if scene is None or digest is None or args.input is not None or not getattr(args, "arena", False):
        raise ValueError("camera scene requires --device, --arena, --camera-scene and --camera-scene-sha256")
    return scene, digest, getattr(args, "camera_hud_safe", False), getattr(args, "camera_msdf", False)


def check_restart(args, opponent, complete):
    solo = getattr(args, "defense_course", False) or getattr(args, "ghost_round", None) is not None
    if (opponent is None and not solo) or complete or args.input is not None or not args.arena:
        raise ValueError(
          "Start reset requires dual-controller, defense course or ordinary ghost round without ranking"
        )


def ghost_options(args):
    tape = getattr(args, "ghost_tape", None), getattr(args, "ghost_tape_sha256", None)
    round_input = (getattr(args, "ghost_round", None), getattr(args, "ghost_round_sha256", None),
                   getattr(args, "ghost_round_index", None))
    if all(value is None for value in (*tape, *round_input)):
        return None
    if args.input is not None or not args.arena:
        raise ValueError("ghost needs a live local --device and --arena")
    if any(value is not None for value in round_input):
        if any(value is not None for value in tape) or any(value is None for value in round_input):
            raise ValueError(
                "use --ghost-round, --ghost-round-sha256 and --ghost-round-index without --ghost-tape"
            )
        selection = load_round_ghost, round_input
    else:
        if any(value is None for value in tape):
            raise ValueError("use both --ghost-tape and --ghost-tape-sha256")
        selection = load_ghost, tape
    conflict = ("opponent_device", "opponent_bindings", "save_tape", "judge_jar")
    if any(getattr(args, field, None) is not None for field in conflict):
        raise ValueError("ghost cannot be combined with a live opponent or ranked tape")
    if getattr(args, "restart_on_start", False) and selection[0] is not load_round_ghost:
        raise ValueError("Start reset requires an ordinary local ghost round, not a full tape")
    return selection


def check_bot(args, opponent, complete, ghost):
    if args.input is not None or not args.arena or opponent is not None or complete or ghost is not None:
        raise ValueError("practice bot requires ordinary local single-controller --arena without tape or ghost")
    if getattr(args, "restart_on_start", False) and not getattr(args, "defense_course", False):
        raise ValueError("practice bot does not support Start reset")


def validate_ground_cue(args, camera):
    ground = getattr(args, "defense_ground", False)
    slopes = getattr(args, "defense_ground_slopes", False)
    if getattr(args, "defense_ground_patch", None) is not None and not slopes:
        raise ValueError("ground patch requires explicit --defense-ground-slopes")
    if slopes and not ground:
        raise ValueError("slope warning requires explicit --defense-ground")
    if ground and (camera is None or not getattr(args, "defense_course", False)):
        raise ValueError("floor warning requires --defense-course and a pinned --camera-scene")


def selected_ghost(args, camera):
    source = ghost_options(args)
    if getattr(args, "ghost_guide", False) and (source is None or camera is not None):
        raise ValueError("--ghost-guide requires a verified ghost and the ordinary isometric arena")
    return source


def convert(args):
    if any(getattr(args, name, None) is not None for name in
           ("fork_tape", "fork_tape_sha256", "fork_accepted_sha256", "fork_tick")):
        from zenith_pad_live_fork import local_fork

        people, skills, info = load_profile(args)
        return local_fork(args, people, skills, info, course_neutral_epoch)
    camera = camera_config(args)
    validate_ground_cue(args, camera)
    ghost_source = selected_ghost(args, camera)
    if getattr(args, "frame_data", False) and (args.input is not None or not args.arena):
        raise ValueError("frame data requires live local --arena")
    people, skills, info = load_profile(args)
    second = opponent_profile(args)
    complete = complete_match(args, second)
    strike_probe = getattr(args, "strike_probe", False)
    if strike_probe and (complete or args.input is not None or not args.arena or ghost_source is not None):
        raise ValueError("--strike-probe needs a live ordinary local --arena")
    if getattr(args, "adaptive_bot", False) and not getattr(args, "practice_bot", False):
        raise ValueError("adaptive movement requires --practice-bot")
    if getattr(args, "practice_tactics", False):
        if not getattr(args, "practice_bot", False) or getattr(args, "adaptive_bot", False):
            raise ValueError("practice tactics requires --practice-bot without --adaptive-bot")
    course = getattr(args, "defense_course", False)
    if course and getattr(args, "practice_bot", False):
        raise ValueError("choose either --defense-course or --practice-bot")
    if course or getattr(args, "practice_bot", False):
        check_bot(args, second, complete, ghost_source)
    restart = getattr(args, "restart_on_start", False)
    shoulder = getattr(args, "parry_shoulder", False)
    if shoulder and (second is None or args.input is not None or not args.arena or complete):
        raise ValueError("right shoulder parry requires ordinary local dual-controller --arena")
    shoulder |= course
    if getattr(args, "mount_switch", False):
        if getattr(args, "show_mount_lean", False) or complete or args.input is not None or not args.arena:
            raise ValueError("mount switch requires ordinary local --arena, without --show-mount-lean")
    if getattr(args, "show_mount_lean", False) and (complete or args.input is not None or not args.arena):
        raise ValueError("mount lean requires ordinary local --arena practice")
    if getattr(args, "live_style", False) and (complete or args.input is not None or not args.arena):
        raise ValueError("live style is only available in ordinary local --arena practice")
    audio_options = audio_config(args)
    if restart:
        check_restart(args, second, complete)
    config = settings(args)
    table = bind(args.library)
    probe = StrikeProbe(table.library) if strike_probe else None
    ghost = None
    if ghost_source is not None:
        loader, arguments = ghost_source
        ghost = loader(table, *arguments, people, guide=getattr(args, "ghost_guide", False))
    with select(args, config, audio_options, table, ghost) as bundle:
        events, descriptor, rumble, observer, sound, camera, style_view, bot = bundle
        result = practice(table, people, skills, events, config, rumble, observer,
                          opponent_skills=second, sound=sound, complete=complete, camera=camera,
                          restart=restart, style_view=style_view, bot=bot, shoulder=shoulder, probe=probe,
                          ghost_retry=restart and ghost is not None)
    result["source"] = descriptor
    result["page"] = info
    if complete:
        return accepted_match(args, result)
    return result


def select_mode(args):
    if getattr(args, "branch_on_start", None) is not None:
        from zenith_pad_live_branch import live_branch

        return live_branch(args)
    return convert(args)


def run(args):
    try:
        if args.output.exists() or args.output.is_symlink():
            raise ValueError("use an unused output path")
        result = select_mode(args)
        data = json.dumps(result, ensure_ascii=False, allow_nan=False, separators=(",", ":"))
        with args.output.open("x", encoding="utf-8") as stream:
            stream.write(data + "\n")
        if result.get("schema") == "zenith-live-same-window-branch-v1":
            print(json.dumps(dict(source="local-native-branch", branched=result["branch"] is not None)))
            return 0
        if result.get("schema") == "zenith-live-local-fork-v1":
            print(json.dumps(dict(source="local-native-fork", tick=result["seed"]["tick"],
                                  ticks=len(result["frames"]), interrupted=result["interrupted"])))
            return 0
        print(json.dumps(dict(source=result["source"], ticks=len(result["frames"]),
                              conflicts=result["simultaneous_trigger_rejections"],
                              unprojected=len(result["unprojected_at_end"]))))
        return 0
    except (OSError, RuntimeError, ValueError, TypeError, OverflowError, AttributeError, RecursionError) as exc:
        print("pad:", exc, file=sys.stderr)
        return 2


def audio_arguments(parser):
    parser.add_argument("--audio-reflection-face", type=int, metavar="INDEX",
                        help="optional zero-based authored camera triangle for local early reflections")
    parser.add_argument("--audio-device", help="opt in to one exact named SDL2 playback device")
    parser.add_argument("--audio-mixer", type=Path, help="first-party native 48 kHz strike mixer")
    parser.add_argument("--audio-mixer-sha256", help="pinned lowercase SHA-256 of --audio-mixer")
    parser.add_argument("--audio-authored-occlusion", action="store_true",
                        help="attenuate obstructed paired impacts using the pinned authored scene")
    parser.add_argument("--audio-spatial-pair", action="store_true",
                        help="optional local Linux dual-seat impact spatialization")


def fork_arguments(parser):
    parser.add_argument("--fork-tape", type=Path, help="verified local tape prefix; single-seat sandbox, unranked")
    parser.add_argument("--fork-tape-sha256", help="pinned SHA-256 of --fork-tape")
    parser.add_argument("--fork-accepted-sha256", help="pinned accepted digest of the original complete tape")
    parser.add_argument("--fork-tick", type=int, help="last source tick included before fresh controller input")


def camera_arguments(parser):
    parser.add_argument("--camera-scene", type=Path, help="optional authored dual-focus camera mesh JSON")
    parser.add_argument("--camera-scene-sha256", help="pinned lowercase SHA-256 of the camera scene")
    parser.add_argument("--camera-hud-safe", action="store_true",
                        help="keep confirmed damage labels in the native dual-focus safe area; color by victim")
    parser.add_argument("--camera-hit-spring", action="store_true",
                        help="recoil from confirmed local hits through the collision-tested native camera")
    parser.add_argument("--camera-scene-wire", action="store_true",
                        help="show the pinned authored camera mesh as x-ray lines")
    parser.add_argument("--camera-msdf", action="store_true",
                        help="use the native RGB caption atlas with --camera-hud-safe")


def arena_arguments(parser):
    parser.add_argument("--arena-present-hz", type=int, choices=(30, 60),
                        help="optional 30 Hz SDL display; native input, combat and sound stay at 60 Hz")
    parser.add_argument("--arena", action="store_true",
                        help="show the actual local practice in a software SDL2 window")
    parser.add_argument("--arena-size", metavar="WIDTHxHEIGHT",
                        help="local window size (640–1920 x 360–1200), fixed 800x450 logical arena")


def register(subparsers):
    parser = subparsers.add_parser("pad", help="local controller practice, no global keyboard events")
    parser.add_argument("--profile", required=True, type=Path)
    parser.add_argument("--catalog", type=Path, help="optional static practice catalog")
    parser.add_argument("--catalog-sha256", help="pinned lowercase SHA-256 of --catalog")
    parser.add_argument("--library", required=True, type=Path)
    feedback = parser.add_mutually_exclusive_group()
    feedback.add_argument("--feedback", type=Path, help="optional GamepadInfo.xml: calculate motor values only")
    feedback.add_argument("--feedback-root", type=Path, help="Linux: case-fold from a loose Resource directory")
    parser.add_argument("--output", required=True, type=Path)
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--input", type=Path)
    source.add_argument("--device", type=int)
    parser.add_argument("--opponent-device", type=int, help="second local SDL2 controller index")
    parser.add_argument("--opponent-bindings", type=Path, help="second seat JSON array of sixteen local skill IDs")
    audio_arguments(parser)
    parser.add_argument("--ticks", type=int)
    parser.add_argument("--save-tape", type=Path, help="new .zdl for one uninterrupted 90-second local practice")
    parser.add_argument("--judge-jar", type=Path, help="trusted local JAR for the existing Java practice judge")
    parser.add_argument("--rumble", action="store_true", help="opt in to local SDL2 controller feedback")
    arena_arguments(parser)
    camera_arguments(parser)
    parser.add_argument("--restart-on-start", action="store_true",
                        help="restart local dual-controller, defense course or ordinary ghost round")
    parser.add_argument("--live-style", action="store_true", help="show local confirmed-action style in the arena")
    fork_arguments(parser)
    parser.add_argument("--branch-on-start", type=int, metavar="TICK",
                        help="unranked dual arena: press Start to branch once from this accepted tick")
    parser.add_argument("--ghost-tape", type=Path, help="verified complete local practice tape for seat 2")
    parser.add_argument("--ghost-tape-sha256", help="pinned lowercase SHA-256 of the local ghost tape")
    parser.add_argument("--mount-switch", action="store_true",
                        help="Player 1 left-stick press enters/exits the authored visual sled")
    parser.add_argument("--show-mount-lean", action="store_true",
                        help="show first-party leaning sled in the arena")
    parser.add_argument("--defense-ground", action="store_true",
                        help="show the defense warning time on a verified authored floor, not its attack range")
    parser.add_argument("--defense-ground-slopes", action="store_true",
                        help="allow one verified authored slope up to 25 degrees for --defense-ground")
    parser.add_argument("--defense-ground-patch", type=int, nargs=2, metavar=("FACE_A", "FACE_B"),
                        help="opt into two connected face indices from the same pinned scene")
    parser.add_argument("--defense-course", action="store_true",
                        help="local real timed-defense drill; right shoulder parries the warned strike")
    parser.add_argument("--practice-tactics", action="store_true",
                        help="let the local bot guard in response to past visible casts")
    parser.add_argument("--practice-bot", action="store_true", help="optional local delayed rule opponent")
    parser.add_argument("--strike-probe", action="store_true", help="show actual local zero-lag strike checks")
    parser.add_argument("--frame-data", action="store_true", help="show real frame states and recent local damage")
    parser.add_argument("--parry-shoulder", action="store_true", help="opt in to right-shoulder local parry")
    parser.add_argument("--ghost-round", type=Path, help="verified complete local ordinary round export")
    parser.add_argument("--ghost-round-sha256", help="pinned SHA-256 of --ghost-round")
    parser.add_argument("--ghost-round-index", type=int, help="one-based round from that exact export")
    parser.add_argument("--ghost-guide", action="store_true",
                        help="show verified seat-1 reference in the ordinary local ghost arena")
    parser.add_argument("--adaptive-bot", action="store_true",
                        help="opt in to delayed Fisher movement of practice bot")
    parser.set_defaults(handler=run, watch_tape=None, prior_tape=(), style_director=False)
