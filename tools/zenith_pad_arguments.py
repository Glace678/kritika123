# 【职责】登记本地手柄练习子命令的公开参数，绑定调用方提供的实际执行入口。
# 【输入输出】父命令解析器和处理函数 → 同一组 pad 帮助、参数、默认值。
# 【不变量】这里不创建窗口、加载库或启动设备；回放可以独立解析。
# 【修改指南】调整选项时对照 pad --help 与普通离线练习入口。
from pathlib import Path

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


def input_arguments(parser):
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


def drill_arguments(parser):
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


def add_pad_command(subparsers, run):
    parser = subparsers.add_parser("pad", help="local controller practice, no global keyboard events")
    input_arguments(parser)
    audio_arguments(parser)
    parser.add_argument("--ticks", type=int)
    parser.add_argument("--save-tape", type=Path, help="new .zdl for one uninterrupted 90-second local practice")
    parser.add_argument("--judge-jar", type=Path, help="trusted local JAR for the existing Java practice judge")
    parser.add_argument("--rumble", action="store_true", help="opt in to local SDL2 controller feedback")
    arena_arguments(parser)
    camera_arguments(parser)
    drill_arguments(parser)
    parser.set_defaults(handler=run, watch_tape=None, prior_tape=(), style_director=False)
