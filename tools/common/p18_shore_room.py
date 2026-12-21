"""自有滨水展景。组件只装载本地操作员指定、已钉住散列的本工程动态库；浏览器不能指定路径。"""

import ctypes as C
import hashlib
import os
import re
import threading
from pathlib import Path

U32 = C.c_uint32
D = C.c_double
F = C.c_float
INTS = "tick microsteps broken bonds marks groups filled fault".split()
REAL = (
    "x z vx vz water_mass wave flow_energy reaction wet cloth_tip reed_peak print_peak "
    "raft_volume stretch contact_depth press_work"
).split()


class Frame(C.Structure):
    _fields_ = (
        [(x, U32) for x in INTS]
        + [(x, D) for x in REAL]
        + [
            ("water", F * 576),
            ("prints", F * 1024),
            ("reed", F * 128),
            ("cork", F * 60),
            ("cape", F * 360),
        ]
    )


def native(path, wanted):
    path = Path(path).resolve()
    if path.name not in {
        "libp18_shore_world.so",
        "p18_shore_x64.dll",
        "p18_shore_i686.dll",
    }:
        raise ValueError("仅可选择本工程滨水展示库")
    if not re.fullmatch("[a-f0-9]{64}", wanted) or path.stat().st_size > 4_000_000:
        raise ValueError("本机库需要固定 SHA-256")
    with path.open("rb") as f:
        if hashlib.file_digest(f, "sha256").hexdigest() != wanted:
            raise ValueError("库与选择的版本不同")
    lib = C.CDLL(os.fspath(path))
    sig = {
        "create": ([C.c_int], C.c_void_p),
        "destroy": ([C.c_void_p], None),
        "control": ([C.c_void_p, D, D, C.c_int, C.c_int], C.c_int),
        "step": ([C.c_void_p, D], C.c_int),
        "view": ([C.c_void_p], C.POINTER(Frame)),
        "view_bytes": ([], U32),
        "error": ([], C.c_char_p),
    }
    for name, (args, val) in sig.items():
        fn = getattr(lib, "kw2_" + name)
        fn.argtypes = args
        fn.restype = val
    if lib.kw2_view_bytes() != C.sizeof(Frame):
        raise ValueError("滨水 ABI 帧长不一致")
    return lib


class Room:
    def __init__(self, path, wanted, filled=True):
        self.lib = native(path, wanted)
        self.lock = threading.Lock()
        self.world = None
        self.replace(filled)

    def replace(self, filled):
        new = self.lib.kw2_create(int(filled))
        if not new:
            raise ValueError(self.lib.kw2_error().decode("ascii", "replace"))
        if self.world:
            self.lib.kw2_destroy(self.world)
        self.world = new

    def close(self):
        with self.lock:
            if self.world:
                self.lib.kw2_destroy(self.world)
                self.world = None

    def view(self, detailed=False):
        with self.lock:
            return self._read(detailed)

    def _read(self, detailed):
        v = self.lib.kw2_view(self.world).contents
        out = {k: getattr(v, k) for k in INTS + REAL}
        if detailed:
            for k in ("water", "prints", "reed", "cork", "cape"):
                out[k] = [round(float(z), 6) for z in getattr(v, k)]
        return out

    def act(self, mode, frames=12, detailed=False):
        inputs = {
            "still": (0, 0, 0, 0),
            "walk": (0.9, 0, 0, 0),
            "turn": (0, -0.9, 0, 0),
            "breeze": (0, 0, 1, 0),
            "lift": (0, 0, 0, 1),
            "walk-breeze": (0.9, 0, 1, 0),
        }
        if (
            mode not in {*inputs, "dry", "pool"}
            or type(frames) is not int
            or not 1 <= frames <= 36
        ):
            raise ValueError("只允许展景动作和 1..36 个显示帧")
        with self.lock:
            if mode in {"pool", "dry"}:
                self.replace(mode == "pool")
                return self._read(detailed)
            if self.lib.kw2_control(self.world, *inputs[mode]) != 1:
                raise ValueError("展景拒绝输入")
            for _ in range(frames):
                if self.lib.kw2_step(self.world, 1.0 / 60.0) != 1:
                    raise ValueError("展景步进失败；可重建本地展景")
            return self._read(detailed)


def run(a):
    room = Room(*a.library, filled=not a.dry)
    try:
        return room.act(a.action, a.frames)
    finally:
        room.close()


def command(commands):
    p = commands.add_parser(
        "shore-world", help="自有展景中的布料、守恒水、软木、芦苇和印迹；不接入游戏"
    )
    p.add_argument("--library", nargs=2, required=True, metavar=("LIB", "SHA256"))
    p.add_argument("--dry", action="store_true")
    p.add_argument(
        "--action",
        choices=("still", "walk", "turn", "breeze", "lift", "walk-breeze"),
        default="walk",
    )
    p.add_argument(
        "--frames", type=int, choices=range(1, 37), default=12, metavar="1..36"
    )
    p.set_defaults(run=run)
