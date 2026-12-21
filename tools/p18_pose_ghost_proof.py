"""对孤立练习 DLR1、公开标记骨架与自写三角表面作独立复核。只写聚合数值，不导出原始动作。"""

import ctypes as C
import hashlib, json, math, struct, sys
from pathlib import Path
import numpy as np
from common.p18_foot_lab import FootLab, Cues, Leg, Solved, D, V, ray, terrain
from zenith_physics_duel import decode


def sha(data):
    return hashlib.sha256(data).hexdigest()


def native_ghost(lib, root):
    source = (root / "original.dlr").read_bytes()
    reference = (root / "reference.bin").read_bytes()
    project = (root / "projection.bin").read_bytes()
    B = C.c_uint8
    u = C.c_uint32
    lib.kpu_duel_backends.argtypes = []
    lib.kpu_duel_backends.restype = u
    lib.kpu_duel_play.argtypes = [C.POINTER(B), u, u, C.POINTER(B), u]
    lib.kpu_duel_play.restype = u
    src = (B * len(source)).from_buffer_copy(source)
    modes = {}
    mask = lib.kpu_duel_backends()
    for i, tag in enumerate(("scalar", "SSE2", "AVX2")):
        if not mask & (1 << i):
            modes[tag] = {"executed": False}
            continue
        a = (B * len(reference))()
        n = lib.kpu_duel_play(src, len(src), i, a, len(a))
        actual = bytes(a[:n])
        modes[tag] = {"bytes": n, "same": actual == reference, "sha256": sha(actual)}
    view = struct.Struct("<4d2i")
    same = 0
    for k in range(len(reference) // 304):
        state = decode(reference[k * 304 : (k + 1) * 304])
        a, b = state["actors"]
        expected = (
            *a["position"][:2],
            *b["position"][:2],
            a["fields"]["hp"],
            b["fields"]["hp"],
        )
        same += expected == view.unpack_from(project, k * view.size)
    return dict(
        bytes=len(source),
        sha256=sha(source),
        native=modes,
        ghost_display_frames_equal_actual=same,
        frame_bytes=304,
        project_bytes=len(project),
    )


def independent_surface(mode, x, z):
    if mode == "ramp":
        return 0.14 * x + 0.1 * z, np.array([-0.14, 1.0, -0.1]) / np.linalg.norm(
            [-0.14, 1.0, -0.1]
        )
    step = math.floor((x + 3) / 0.25)
    return 0.085 * (step % 5 - 2), np.array([0.0, 1.0, 0.0])


def foot_oracle(lab, mode):
    counts = dict(planted=0, swing=0, reached=0, unreachable=0)
    maxima = np.zeros(6)
    tri = set()
    drops = []
    for i in range(len(lab.rows)):
        s = lab.sample(i, mode)
        drops.append(s["pelvis_shift_m"])
        for leg in s["legs"]:
            src = np.array(leg["source"])
            result = np.array(leg["solved"])
            target = np.array(leg["target"])
            gt, normal = independent_surface(mode, *target[[0, 2]])
            upper = abs(
                np.linalg.norm(src[0] - src[1]) - np.linalg.norm(result[0] - result[1])
            )
            lower = abs(
                np.linalg.norm(src[1] - src[2]) - np.linalg.norm(result[1] - result[2])
            )
            tri.add(leg["triangle"])
            q = np.array(leg["sole_quaternion"])
            w = q[0]
            axis = q[1:]
            up = np.array([0.0, 1.0, 0.0])
            rotated = up + 2 * np.cross(axis, np.cross(axis, up) + w * up)
            if leg["planted"]:
                counts["planted"] += 1
                counts["reached" if leg["reachable"] else "unreachable"] += 1
                err = np.linalg.norm(target - result[2]) if leg["reachable"] else 0.0
                ori = np.linalg.norm(rotated - normal)
            else:
                counts["swing"] += 1
                err = np.max(abs(result - src - np.array([0, s["pelvis_shift_m"], 0])))
                ori = 0.0
            maxima = np.maximum(
                maxima,
                [
                    upper,
                    lower,
                    abs(leg["ground_y"] - gt),
                    np.linalg.norm(normal - leg["ground_normal"]),
                    err,
                    ori,
                ],
            )
    return dict(
        counts,
        observed_frames=len(lab.rows),
        triangles_actually_hit=len(tri),
        max_upper_length_error_m=maxima[0],
        max_lower_length_error_m=maxima[1],
        max_height_error_m=maxima[2],
        max_surface_normal_error=maxima[3],
        max_reported_reachable_or_swing_error_m=maxima[4],
        max_planted_sole_up_error=maxima[5],
        pelvis_min_m=min(drops),
        pelvis_max_m=max(drops),
    )


def negative(lab):
    grid = terrain("ramp")
    try:
        ray(lab.lib, grid, 5, 6)
        missing = False
    except ValueError:
        missing = True
    a = Leg(V(0, 1, 0), V(0, 0.55, 0.15), V(0, 0.12, 0), V(10, 0.12, 0), V(0, 1, 0), 1)
    b = Leg(
        V(0.3, 1, 0),
        V(0.3, 0.55, 0.15),
        V(0.3, 0.12, 0),
        V(0.3, 0.12, 0),
        V(0, 1, 0),
        0,
    )
    inp = (Leg * 2)(a, b)
    out = (Solved * 2)()
    drop = D()
    status = lab.lib.kzg_legs(inp, out, C.byref(drop))
    return dict(
        ray_outside_refused=missing,
        status=status,
        impossible_reported_reachable=bool(out[0].reached),
        impossible_residual_m=out[0].error,
    )


def cues(lib):
    a = Cues()
    b = Cues()
    lib.kzg_cues_start(C.byref(a), 2027)
    lib.kzg_cues_start(C.byref(b), 2027)
    peak = np.zeros(5)
    opens = 0
    for t in range(3600):
        yaw = 180 if t < 1800 else -180
        bpm = 65 if t < 1200 else 145
        if not all(lib.kzg_cues_step(C.byref(x), 1 / 60, bpm, yaw) for x in (a, b)):
            raise ValueError("cues rejected")
        if not 0 <= a.blink <= 1 or bytes(a) != bytes(b):
            raise ValueError("nonrepeatable appearance")
        opens += a.blink > 0
        peak = np.maximum(peak, np.abs([a.eye, a.neck, a.chest, a.breath, a.blink]))
    return dict(
        seconds=60,
        authored_bpm=[65, 145],
        blinks=a.blinks,
        closing_or_opening_frames=opens,
        maxima=peak.tolist(),
        deterministic_equals_second_seeded_run=True,
    )


def main():
    root = Path(sys.argv[1])
    lib = root / "libp18_pose_timebox.so"
    track = Path(sys.argv[2])
    lab = FootLab(str(lib), sha(lib.read_bytes()), str(track), sys.argv[3])
    doc = {"source": lab.metadata()}
    cases = {
        "native_ghost": lambda: native_ghost(lab.lib, root),
        "ramp": lambda: foot_oracle(lab, "ramp"),
        "steps": lambda: foot_oracle(lab, "steps"),
        "negative": lambda: negative(lab),
        "cues": lambda: cues(lab.lib),
    }
    for tag, fn in cases.items():
        try:
            doc[tag] = fn()
        except (ValueError, OSError, ArithmeticError) as exc:
            doc[tag] = {"error": str(exc)}
    (root / "pose-proof.json").write_text(json.dumps(doc, allow_nan=False, indent=2))
    print(json.dumps(doc, allow_nan=False))


if __name__ == "__main__":
    main()
