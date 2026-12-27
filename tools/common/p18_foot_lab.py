"""【模块职责】用公开 TRC 表面标记驱动自有坡面、台阶上的双骨显示骨架。
【上游与边界】保存左右腿标记原顺序；未实测的关节中心与地面反力不能当作输入。"""

import ctypes as C
import math
from pathlib import Path
import numpy as np
from .p18_motion_features import raw_trc, checked

D = C.c_double
V = D * 3


class Hit(C.Structure):
    _fields_ = [("height", D), ("normal", V), ("triangle", C.c_uint32)]


class Leg(C.Structure):
    _fields_ = [
        ("hip", V),
        ("knee", V),
        ("ankle", V),
        ("target", V),
        ("up", V),
        ("planted", C.c_uint32),
    ]


class Solved(C.Structure):
    _fields_ = [
        ("hip", V),
        ("knee", V),
        ("ankle", V),
        ("sole", D * 4),
        ("error", D),
        ("reached", C.c_uint32),
    ]


class Cues(C.Structure):
    _fields_ = [
        (n, D)
        for n in (
            "t",
            "next",
            "last",
            "phase",
            "eye",
            "neck",
            "chest",
            "breath",
            "blink",
        )
    ] + [("rng", C.c_uint32), ("blinks", C.c_uint32)]


def bind(path, sha):
    lib = C.CDLL(str(checked(Path(path), sha, 3 * 1024**2)))
    for name, types, result in [
        ("kzg_ground_ray", [C.POINTER(D), C.c_uint32, D, D, C.POINTER(Hit)], C.c_int),
        ("kzg_legs", [C.POINTER(Leg), C.POINTER(Solved), C.POINTER(D)], C.c_int),
        ("kzg_cues_start", [C.POINTER(Cues), C.c_uint32], None),
        ("kzg_cues_step", [C.POINTER(Cues), D, D, D], C.c_int),
    ]:
        fn = getattr(lib, name)
        fn.argtypes = types
        fn.restype = result
    return lib


def height(mode, x, z, cell):
    if mode == "ramp":
        return 0.14 * x + 0.1 * z
    if mode == "steps":
        return 0.085 * (int(cell) % 5 - 2)
    if mode == "flat":
        return 0.0
    raise ValueError("unknown authored test surface")


def terrain(mode):
    verts = []
    for i in range(24):
        a = -3 + i * 0.25
        b = a + 0.25
        p = [
            [x, height(mode, x, z, i), z] for x, z in ((a, -3), (b, -3), (b, 3), (a, 3))
        ]
        verts.extend([p[0], p[1], p[2], p[0], p[2], p[3]])
    return np.ascontiguousarray(verts, dtype="f8").reshape(-1, 3, 3)


def ray(lib, grid, x, z):
    hit = Hit()
    if not lib.kzg_ground_ray(
        grid.ctypes.data_as(C.POINTER(D)), len(grid), x, z, C.byref(hit)
    ):
        raise ValueError("foot outside the authored surface")
    return hit


def appearance(lib, rows, rate):
    # 作者参数，不从人的轨迹估计心率/视线。按源帧间隔推进本机视觉控制器。
    state = Cues()
    lib.kzg_cues_start(C.byref(state), 2027)
    out = []
    prior = 0
    for k in rows:
        target = int(k) + 1
        for tick in range(prior + 1, target + 1):
            yaw = 80 * math.sin(tick / rate * 1.7)
            if not lib.kzg_cues_step(C.byref(state), 1 / rate, 85, yaw):
                raise ValueError("artist pose cue outside fixed display parameters")
        out.append(
            dict(
                eye=state.eye,
                neck=state.neck,
                chest=state.chest,
                breath=state.breath,
                blink=state.blink,
            )
        )
        prior = target
    return out


def leg_markers(names, side):
    return [names.index(f"{side}.{marker}") for marker in ("ASIS", "Knee", "Ankle", "Heel")]


class FootLab:
    def __init__(self, libpath, lsha, trc, tsha):
        self.lib = bind(libpath, lsha)
        names, frames, t, rate, pos = raw_trc(Path(trc), tsha)
        self.rate = rate
        self.sha = tsha
        indices = [leg_markers(names, "L"), leg_markers(names, "R")]
        tracks = pos[:, indices, :]
        present = np.isfinite(tracks).all(axis=(1, 2, 3))
        self.rows = np.flatnonzero(present)
        self.frames = frames[self.rows]
        self.data = tracks[self.rows].copy()
        if len(self.rows) < 3:
            raise ValueError("need observed heel, knee, ankle and pelvis markers")
        floor = float(np.quantile(self.data[:, :, 3, 1], 0.025))
        root = self.data[0, :, 0, :].mean(axis=0)
        self.data -= np.array([root[0], floor, root[2]])
        heels = self.data[:, :, 3, 1]
        self.plant = heels < 0.045
        self.surfaces = {m: terrain(m) for m in ("ramp", "steps", "flat")}
        self.appearance = appearance(self.lib, self.rows, self.rate)

    def metadata(self):
        return dict(
            observed_rows=len(self.rows),
            source_rate_hz=self.rate,
            source_sha256=self.sha,
            first_frame=int(self.frames[0]),
            last_frame=int(self.frames[-1]),
            marker_semantics="surface-marker display proxy; a low heel is not measured ground reaction",
        )

    def sample(self, k, mode):
        if not 0 <= k < len(self.rows) or mode not in self.surfaces:
            raise ValueError("unknown observed frame or surface")
        grid = self.surfaces[mode]
        legs = (Leg * 2)()
        output = (Solved * 2)()
        dy = D()
        hits = []
        for i, markers in enumerate(self.data[k]):
            hip, knee, ankle, heel = markers
            h = ray(self.lib, grid, float(ankle[0]), float(ankle[2]))
            hits.append(h)
            target = ankle.copy()
            target[1] = h.height + ankle[1] - heel[1]
            legs[i] = Leg(
                V(*hip),
                V(*knee),
                V(*ankle),
                V(*target),
                V(*h.normal),
                int(self.plant[k, i]),
            )
        if not self.lib.kzg_legs(legs, output, C.byref(dy)):
            raise ValueError("native display skeleton refused")
        rows = [
            self.summary(a, b, h) for a, b, h in zip(legs, output, hits, strict=True)
        ]
        return dict(
            frame=int(self.frames[k]),
            surface=mode,
            pelvis_shift_m=dy.value,
            legs=rows,
            artist_cues=self.appearance[k],
        )

    @staticmethod
    def summary(a, b, hit):
        return dict(
            source=[list(a.hip), list(a.knee), list(a.ankle)],
            solved=[list(b.hip), list(b.knee), list(b.ankle)],
            target=list(a.target),
            ground_y=hit.height,
            ground_normal=list(hit.normal),
            triangle=int(hit.triangle),
            planted=bool(a.planted),
            reachable=bool(b.reached),
            error_m=b.error,
            sole_quaternion=list(b.sole),
        )
