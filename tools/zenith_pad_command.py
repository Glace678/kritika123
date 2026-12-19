# 【模块职责】将标准手柄事件送入现有双人练习入口，每帧保留原始请求、消费序号和与普通 duel 互通的输入。
# 【上游入口与下游输出】pad 子命令，显式选择本地输入回放或一台 SDL2 设备。只新建用户指定结果文件。
# 【线程模型与不变量】独立进程单线程，每个事件按序投递。热拔出、错误设备、超限或失步时退出，不猜下一席。
# 【安全修改指南（供人类与轻量 AI 阅读）】不要注入系统按键。记录动作不代表游戏授权，练习反馈不控制硬件。

from contextlib import contextmanager, nullcontext
from hashlib import sha256
import json
from pathlib import Path
import sys
import time

from zenith_pad import bindings
from zenith_pad_feedback import MAX_CONFIG_BYTES, load_feedback, parse_feedback
from zenith_linux_volume import loose_bytes
from zenith_pad_page import select_page
from zenith_pad_practice import practice
from zenith_pad_rumble import rumble_output
from zenith_pad_sdl import open_device, runtime
from zenith_pad_window import arena_output, capture, screen
from zenith_physics import bind, integer
from zenith_physics_duel import owners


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


def live(device, ticks, window, descriptor, arena=False):
    initial = device.initial(window)
    total = 0
    start = time.perf_counter_ns()
    for index in range(ticks):
        scheduled = start + index * 1_000_000_000 // 60
        remaining = scheduled - time.perf_counter_ns()
        if remaining > 0:
            time.sleep(remaining / 1e9)
        if time.perf_counter_ns() - scheduled > 250_000_000:
            raise RuntimeError("practice clock overrun")
        batch = initial + capture(window, device, descriptor)
        if not arena and index % 15 == 0:
            window.tick(index + 1, ticks)
        initial = []
        total += len(batch)
        if total > 50000 or len(batch) > 4096:
            raise ValueError("live recording limit reached")
        yield batch, 0
        if "stopped" in descriptor:
            break


@contextmanager
def select(args, feedback=None):
    wants_rumble = getattr(args, "rumble", False)
    wants_arena = getattr(args, "arena", False)
    if wants_rumble and (args.input is not None or feedback is None):
        raise ValueError("--rumble requires --device and an explicit feedback configuration")
    if args.input is not None:
        if wants_arena:
            raise ValueError("--arena requires --device")
        if args.ticks is not None:
            raise ValueError("--ticks applies only to --device")
        digest = getattr(args, "input_sha256", None)
        yield rows(read(args.input, 8 << 20, digest)), {"source": "controller-event-replay"}, None, None
        return
    ticks = integer(args.ticks, 1, 3600)
    with runtime() as (lib, version), screen(lib, wants_arena) as window, open_device(lib, args.device) as device:
        descriptor = {"source": "sdl2", "version": version, "controller_only": True}
        target = rumble_output(device, window) if wants_rumble else nullcontext(None)
        display = arena_output(window) if wants_arena else nullcontext(None)
        with target as rumble, display as view:
            observer = view.draw if view is not None else None
            yield live(device, ticks, window, descriptor, wants_arena), descriptor, rumble, observer
        if wants_arena:
            descriptor["display"] = "SDL2 software local arena"
        if rumble is not None:
            descriptor["rumble"] = rumble.report()


def load_profile(args):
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


def convert(args):
    people, skills, info = load_profile(args)
    config = settings(args)
    table = bind(args.library)
    with select(args, config) as (events, descriptor, rumble, observer):
        result = practice(table, people, skills, events, config, rumble, observer)
    result["source"] = descriptor
    result["page"] = info
    return result


def run(args):
    try:
        if args.output.exists() or args.output.is_symlink():
            raise ValueError("use an unused output path")
        result = convert(args)
        data = json.dumps(result, ensure_ascii=False, allow_nan=False, separators=(",", ":"))
        with args.output.open("x", encoding="utf-8") as stream:
            stream.write(data + "\n")
        print(json.dumps(dict(source=result["source"], ticks=len(result["frames"]),
                              conflicts=result["simultaneous_trigger_rejections"],
                              unprojected=len(result["unprojected_at_end"]))))
        return 0
    except (OSError, RuntimeError, ValueError, TypeError, OverflowError, AttributeError, RecursionError) as exc:
        print("pad:", exc, file=sys.stderr)
        return 2


def register(subparsers):
    parser = subparsers.add_parser("pad", help="single-controller local practice, no global keyboard events")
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
    parser.add_argument("--ticks", type=int)
    parser.add_argument("--rumble", action="store_true", help="opt in to local SDL2 controller feedback")
    parser.add_argument("--arena", action="store_true",
                        help="show the actual local practice in a software SDL2 window")
    parser.set_defaults(handler=run)
