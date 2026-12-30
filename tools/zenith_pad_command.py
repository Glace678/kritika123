# 【模块职责】将标准手柄事件送入现有双人练习入口，每帧保留原始请求、消费序号和与普通 duel 互通的输入。
# 【上游入口与下游输出】pad 子命令，显式选择本地回放或一至两台 SDL2 设备。只新建用户指定结果文件。
# 【线程模型与不变量】独立进程单线程，每个事件按序投递。热拔出、错误设备、超限或失步时退出，不猜下一席。
# 【安全修改指南（供人类与轻量 AI 阅读）】不要注入系统按键。记录动作不代表游戏授权，练习反馈不控制硬件。

from contextlib import ExitStack, contextmanager, nullcontext
from hashlib import sha256
import json
from os import fstat
import sys

from common.new_output import new_output_path
from zenith_pad_arguments import add_pad_command
from zenith_pad_live_input import course_neutral_epoch, live
from zenith_pad_presentation import (
    arena_window_size, attach_practice_bot, camera_metadata, ghost_events, live_descriptor,
    present_rate, set_overlays, show_ghost,
)
from zenith_pad import bindings
from zenith_pad_audio import live_audio
from zenith_pad_camera import live_camera
from zenith_pad_ghost import load_ghost, load_round_ghost
from zenith_pad_feedback import MAX_CONFIG_BYTES, load_feedback, parse_feedback
from zenith_linux_volume import loose_bytes
from zenith_pad_page import select_page
from zenith_pad_practice import practice
from zenith_pad_rumble import rumble_output
from zenith_pad_sdl import open_device, runtime
from zenith_pad_strike_probe import StrikeProbe
from zenith_pad_window import arena_output, screen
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
    if path.is_symlink() or not path.is_file():
        raise ValueError("use a bounded regular input file")
    with path.open("rb") as stream:
        size = fstat(stream.fileno()).st_size
        if size > limit:
            raise ValueError("use a bounded regular input file")
        raw = stream.read(size + 1)
    if len(raw) != size:
        raise ValueError("input size changed during reading")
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


def replay_input(args, wants_arena):
    if wants_arena:
        raise ValueError("--arena requires --device")
    if args.ticks is not None:
        raise ValueError("--ticks applies only to --device")
    events = rows(read(args.input, 8 << 20, getattr(args, "input_sha256", None)))
    return events, {"source": "controller-event-replay"}, None, None, None, None, None, None


@contextmanager
def select(args, feedback=None, audio_options=None, native=None, ghost=None):
    wants_rumble = getattr(args, "rumble", False)
    wants_arena = getattr(args, "arena", False)
    complete = getattr(args, "save_tape", None) is not None
    arena_size = arena_window_size(args, complete)
    if wants_rumble and (args.input is not None or feedback is None):
        raise ValueError("--rumble requires --device and an explicit feedback configuration")
    if args.input is not None:
        yield replay_input(args, wants_arena)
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
        with (second as opponent, target as rumble, display as view, audio as sound,
              ExitStack() as camera_lifetime):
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
            mounted = camera_lifetime.enter_context(camera_scope)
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


def practice_mode(args, second, complete, ghost_source):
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
    return course


def validate_arena_overlays(args, complete):
    if getattr(args, "mount_switch", False):
        if getattr(args, "show_mount_lean", False) or complete or args.input is not None or not args.arena:
            raise ValueError("mount switch requires ordinary local --arena, without --show-mount-lean")
    if getattr(args, "show_mount_lean", False) and (complete or args.input is not None or not args.arena):
        raise ValueError("mount lean requires ordinary local --arena practice")
    if getattr(args, "live_style", False) and (complete or args.input is not None or not args.arena):
        raise ValueError("live style is only available in ordinary local --arena practice")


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
    course = practice_mode(args, second, complete, ghost_source)
    restart = getattr(args, "restart_on_start", False)
    shoulder = getattr(args, "parry_shoulder", False)
    if shoulder and (second is None or args.input is not None or not args.arena or complete):
        raise ValueError("right shoulder parry requires ordinary local dual-controller --arena")
    shoulder |= course
    validate_arena_overlays(args, complete)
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


def save_new_result(target, data):
    """Publish a new, complete local receipt. A failed write must not block a later retry."""
    with new_output_path(target, ".pad-output-", "practice.json") as staged:
        with staged.open("x", encoding="utf-8") as stream:
            stream.write(data + "\n")


def run(args):
    try:
        if args.output.exists() or args.output.is_symlink():
            raise ValueError("use an unused output path")
        result = select_mode(args)
        data = json.dumps(result, ensure_ascii=False, allow_nan=False, separators=(",", ":"))
        save_new_result(args.output, data)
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


def register(subparsers):
    add_pad_command(subparsers, run)
