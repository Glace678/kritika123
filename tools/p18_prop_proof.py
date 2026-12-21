"""自有网格：以解析盒体、独立成对有向边、精确浮点体积和帽面层级核对实际 ABI。"""

import ctypes as C
import hashlib
import json
from math import sin, cos, tau
from pathlib import Path
import sys
from time import perf_counter, perf_counter_ns
import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tools/zenith_physics_tests"))
from common.p18_prop_section import bind, split, exhibition, D
from common.p18_section_props import tile, archipelago, reference_boxes
from zenith_physics_slice import prepare, Handle
from slice_oracle import check_part, volume


def materials(mesh, parts):
    area = 0.0
    worst = 0.0
    uv_error = 0.0
    orig = volume(mesh)
    body = 0.0
    for half in parts:
        signed, _ = check_part(half)
        body += signed
        uv = np.array(half["cap_corner_uv"]).reshape(-1, 3, 2)
        if np.max(uv) > 1 + 1e-9 or np.min(uv) < -1e-9:
            raise ValueError("cap UV outside domain")
        q = uv[:, 1] - uv[:, 0]
        r = uv[:, 2] - uv[:, 0]
        uv_area = abs((q[:, 0] * r[:, 1] - q[:, 1] * r[:, 0]).sum()) / 2
        dims = np.diff(np.array(half["cap_uv_bounds"]), axis=0)[0]
        uv_error = max(uv_error, abs(uv_area * np.prod(dims) - half["cap_area"]))
        uv_src = np.array(half["uv"])
        xyz = np.array(half["positions"])
        coords = xyz[:, :2] * [0.1, 0.15] + [0.4, 0.4]
        worst = max(worst, np.max(abs(uv_src - coords)))
    if abs(orig - body) > 1e-8 or uv_error > 1e-8 or worst > 1e-9:
        raise ValueError("volume or material changed")
    return dict(
        total=body,
        volume_error=abs(orig - body),
        uv_area_error=uv_error,
        skin_uv_max_error=worst,
        max_open_edges=0,
        euler=[p["euler"] for p in parts],
        loops=parts[0]["loops"],
        holes=parts[0]["holes"],
    )


def boxes(shapes):
    volumes = np.array([np.prod(d) for p, d in shapes])
    centres = np.array([p for p, d in shapes])
    mass = volumes.sum()
    center = np.average(centres, axis=0, weights=volumes)
    tensor = np.zeros((3, 3))
    for (p, ds), m in zip(shapes, volumes, strict=True):
        d = np.array(ds)
        offset = p - center
        tensor += np.diag((d @ d - d * d) * m / 12) + m * (
            (offset @ offset) * np.eye(3) - np.outer(offset, offset)
        )
    return mass, center, tensor


def axis_cut(lib, shift=None):
    mesh = tile() if shift is None else archipelago()
    parts, ns = split(lib, mesh, [0, 0, 1, 0.125])
    audit = materials(mesh, parts)
    error = 0.0
    for side, (lo, hi) in zip(parts, [(-1, 0.125), (0.125, 1)], strict=True):
        shapes = reference_boxes(0, lo, hi)
        if shift is not None:
            shapes += reference_boxes(shift, lo, hi)
        mass, center, I = boxes(shapes)
        row = np.array(side["inertia"]).reshape(3, 3)
        error = max(
            error,
            abs(mass - side["volume"]),
            np.max(abs(center - side["center"])),
            np.max(abs(I - row)),
        )
        if min(np.linalg.eigvalsh(row)) <= 0:
            raise ValueError("inertia is not positive")
    if error > 1e-8:
        raise ValueError("analytic box moments differ")
    return dict(
        audit, analytic_max_error=error, cap_area=parts[0]["cap_area"], native_ns=ns
    )


def cylinder(n, bands):
    xyz = []
    tri = []
    for z in np.linspace(-1, 1, bands + 1):
        xyz.extend([[cos(tau * i / n), sin(tau * i / n), float(z)] for i in range(n)])
    for j in range(bands):
        for i in range(n):
            a = j * n + i
            b = j * n + (i + 1) % n
            tri.extend([[a, b, b + n], [a, b + n, a + n]])
    a = len(xyz)
    xyz.extend([[0, 0, -1], [0, 0, 1]])
    base = bands * n
    for i in range(n):
        j = (i + 1) % n
        tri.extend([[a, j, i], [a + 1, base + i, base + j]])
    return dict(positions=xyz, triangles=tri)


def call(lib, v, f, p):
    h = Handle()
    t = perf_counter_ns()
    code = lib.kzs_slice_mesh_v2(v, len(v), f, len(f), p, C.byref(h))
    ns = perf_counter_ns() - t
    if h:
        lib.kpu_mesh_release(h)
    return code, ns


def performance(lib, n, bands):
    v, f = prepare(cylinder(n, bands))
    p = (D * 4)(0.12, 0.08, 1, 0.013)
    outcomes = [call(lib, v, f, p) for _ in range(3)]
    times = [ns / 1e6 for code, ns in outcomes]
    if len(f) != 4000:
        raise ValueError("wrong independent quadrangulation")
    return dict(
        triangles=len(f),
        azimuth_segments=n,
        axial_bands=bands,
        codes=[x[0] for x in outcomes],
        samples_ms=times,
        median_ms=sorted(times)[1],
        passes_065=all(code == 1 and ns < 650000 for code, ns in outcomes),
    )


def rejection(lib):
    mesh = tile()
    v, f = prepare(mesh)
    cases = [
        ("open", v, f[:-1], [0, 0, 1, 0]),
        ("above", v, f, [0, 0, 1, 2]),
        ("tangent", v, f, [0, 0, 1, 1]),
        ("outside_by_0.1um", v, f, [0, 0, 1, 1.0000001]),
    ]
    out = {}
    for tag, verts, faces, plane in cases:
        if isinstance(faces, list):
            faces = (type(f)._type_ * len(faces))(*faces)
        out[tag] = call(lib, verts, faces, (D * 4)(*plane))[0]
    return out


def chain(lib):
    d = exhibition(lib, 27, 3)
    bodies = d["pieces"]
    old = [(i, l, uv) for b in bodies for i, l, uv in b["old_caps"]]
    uv = [u for i, l, pair in old for u in pair]
    if len(bodies) != 4 or not old or max(uv) > 1 + 1e-8 or min(uv) < -1e-8:
        raise ValueError("lost history")
    return dict(
        steps=d["steps"],
        bodies=4,
        layers=sorted(set(l for i, l, pair in old)),
        inherited_faces=len(old),
        mass_error=abs(sum(b["volume"] for b in bodies) - 62),
        earlier_uv_range=[min(uv), max(uv)],
    )


def main():
    libfile = Path(sys.argv[1])
    result = Path(sys.argv[2])
    t = perf_counter()
    lib = bind(libfile, hashlib.sha256(libfile.read_bytes()).hexdigest())
    cases = {
        "plate": lambda: axis_cut(lib),
        "separate_plates": lambda: axis_cut(lib, 9),
        "chain": lambda: chain(lib),
        "4000_short_boundary": lambda: performance(lib, 50, 39),
        "4000_long_boundary": lambda: performance(lib, 250, 7),
        "boundary": lambda: rejection(lib),
    }
    doc = {}
    for key, fn in cases.items():
        try:
            doc[key] = fn()
        except (ValueError, RuntimeError, ArithmeticError) as e:
            doc[key] = {"error": str(e)}
    doc["seconds"] = perf_counter() - t
    result.write_text(json.dumps(doc, allow_nan=False, indent=2))
    print(json.dumps(doc, allow_nan=False))


if __name__ == "__main__":
    main()
