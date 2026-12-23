# 【职责】配置本地练习展示、相机、提示和对手；不直接写物理或玩家存档。
# 【输入输出】窗口、视图和已选配置 → 呈现元数据与仅限练习的对手。
# 【不变量】提示与回放不改变训练帧率或原职业数值，窗口设置只对选择的模式生效。
# 【修改指南】改布局后分别复测无显示回放、窗口练习与其释放路径。
from zenith_dojo_view import relative_cast_bounds
from zenith_pad_bot import DefenseCourse, PracticeBot, TacticalBot
from zenith_pad_frame_data import FrameData
from zenith_pad_mount import MountLean
from zenith_pad_practice import RESTART
from zenith_physics import integer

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


def attach_warning_bounds(api, view, descriptor, mounted):
    projection = "isometric" if mounted is None else "checked-native-perspective"
    try:
        limits = relative_cast_bounds(api.library)
    except ValueError:
        return
    if limits is not None:
        view.warning_bounds = limits
        descriptor["warningBounds"] = dict(radius=limits[0], halfHeight=limits[1], projection=projection)
