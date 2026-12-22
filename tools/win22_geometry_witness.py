"""Verify a trusted build of our Windows geometry DLL against independent mesh topology/volume.
Use: python tools/win22_geometry_witness.py OWN_BUILD_DIRECTORY NEW_REPORT.json.
Only authored procedural meshes are used. No original client assets are modified or claimed tested.
"""
import argparse
import ctypes as ct
import hashlib
import json
from pathlib import Path
from time import perf_counter_ns
import sys

TOOLS = Path(__file__).resolve().parent
sys.path.insert(0, str(TOOLS / "zenith_physics_tests"))
from mesh_fixtures import prism, islands, plane
from slice_oracle import require, verify, volume
from zenith_physics import vector
from zenith_physics_slice import configure, prepare, split


def run(build, report):
    dll = build / "geometry.dll"
    digest = hashlib.sha256(dll.read_bytes()).hexdigest()
    stamp = json.loads((build / "native-build.json").read_text(encoding="utf8"))
    require(digest == stamp["sha256"][dll.name], "not the selected build artifact")
    native = ct.CDLL(str(dll.resolve()))
    configure(native)
    fixtures = [("solid", prism()), ("hollow", prism(16, True)), ("two-islands", islands())]
    rows = []
    for name, mesh in fixtures:
        vertices, faces = prepare(mesh)
        vol = volume(mesh)
        for seed in range(1, 25):
            cut = vector(plane(seed), 4)
            start = perf_counter_ns()
            halves = split(native, vertices, faces, cut)
            elapsed = perf_counter_ns() - start
            result = verify(vol, halves, True)
            rows.append(dict(fixture=name, seed=seed, elapsed_ns=elapsed, **result))
    times = sorted(r["elapsed_ns"] for r in rows)
    receipt = dict(dll_sha256=digest, fixture_cuts=len(rows), halves_checked=2*len(rows),
                   max_drift=max(r["drift"] for r in rows), max_attribute_drift=max(r["attribute_peak"] for r in rows),
                   p95_native_and_copy_ns=times[(95*len(times)-1)//100], measured=rows)
    with report.open("x", encoding="utf8") as out:
        json.dump(receipt, out, indent=2)
    print({k:v for k,v in receipt.items() if k!="measured"})


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("build", type=Path)
    cli.add_argument("report", type=Path)
    args = cli.parse_args()
    run(args.build, args.report)
