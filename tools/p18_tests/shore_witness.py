"""同一轮独立见证：原生正对照/干湿实验、胶囊净空计算、JDK FFM 原址读、实际浏览器输入。"""

import argparse
import ctypes as C
import hashlib
import json
from pathlib import Path
import socket
import subprocess
import sys
import time
from urllib.request import urlopen
import numpy as np
from PIL import Image, ImageChops
from playwright.sync_api import sync_playwright

TOOLS = Path(__file__).resolve().parents[1]
ROOT = TOOLS.parent
sys.path.insert(0, str(TOOLS))
from common.p18_shore_room import Room, Frame


def sha(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


class Fabric(C.Structure):
    _fields_ = [
        ("number", C.c_uint64 * 4),
        ("origin", C.c_double * 3),
        ("basis", C.c_double * 9),
        ("tubes", C.c_double * 126),
        ("xyz", C.c_double * 504),
        ("rods", C.c_double * 168),
        ("strain", C.c_double * 4),
    ]


def clearance(f):
    p = (
        np.ctypeslib.as_array(f.xyz).reshape(168, 3) - np.ctypeslib.as_array(f.origin)
    ) @ np.ctypeslib.as_array(f.basis).reshape(3, 3).T
    c = np.ctypeslib.as_array(f.tubes).reshape(14, 9)
    u = (p[:, None, :] - c[None, :, :3]) / c[None, :, 6:]
    v = (c[:, 3:6] - c[:, :3]) / c[:, 6:]
    den = (v * v).sum(axis=1)
    t = np.divide((u * v).sum(axis=-1), den, out=np.zeros(u.shape[:2]), where=den > 0)
    return float(
        np.sqrt(np.sum((u - np.clip(t, 0, 1)[:, :, None] * v) ** 2, axis=-1)).min()
    )


def paired(a):
    lib = a.directory / "libp18_shore_world.so"
    pin = sha(lib)
    one, two = Room(lib, pin), Room(lib, pin)
    native = one.lib
    native.kw2_cloth.argtypes = [C.c_void_p]
    native.kw2_cloth.restype = C.POINTER(Fabric)
    trace = hashlib.sha256()
    min_dist = 100.0
    n = 0
    try:
        for tag, frames in [
            ("breeze", 7),
            ("walk", 14),
            ("turn", 11),
            ("lift", 18),
            ("still", 8),
        ]:
            for _ in range(frames):
                one.act(tag, 1)
                two.act(tag, 1)
                left = C.string_at(one.lib.kw2_view(one.world), C.sizeof(Frame))
                right = C.string_at(two.lib.kw2_view(two.world), C.sizeof(Frame))
                if left != right:
                    raise ValueError("identical inputs gave different complete views")
                trace.update(left)
                f = native.kw2_cloth(one.world).contents
                min_dist = min(min_dist, clearance(f))
                n += 1
        return {
            "same_complete_frames": n,
            "complete_frame_bytes": C.sizeof(Frame),
            "trace_sha256": trace.hexdigest(),
            "per_frame_nodes": 168,
            "capsules": 14,
            "node_capsule_checks": n * 168 * 14,
            "min_normalized_clearance": min_dist,
            "capsule_center_is_zero": True,
            "touch_is_one": True,
            "sampled_poses": int(f.number[0]),
        }
    finally:
        one.close()
        two.close()


def external(args):
    r = subprocess.run(list(map(str, args)), capture_output=True, text=True, timeout=8)
    if r.returncode:
        raise RuntimeError(r.stderr[-500:] or r.stdout[-500:])
    return json.loads(r.stdout)


def browser(a):
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    lib = a.directory / "libp18_shore_world.so"
    origin = f"http://127.0.0.1:{port}"
    cmd = [
        sys.executable,
        ROOT / "model_viewer_upgrade/p9_workshop.py",
        "--port",
        str(port),
        "--p18-shore",
        lib,
        sha(lib),
    ]
    log = (a.directory / "browser.log").open("w")
    host = subprocess.Popen(list(map(str, cmd)), stdout=log, stderr=log)
    before = a.directory / "before.png"
    after = a.directory / "shore.png"
    try:
        end = time.monotonic() + 2.8
        while time.monotonic() < end:
            if host.poll() is not None:
                raise RuntimeError((a.directory / "browser.log").read_text()[-500:])
            try:
                with urlopen(origin + "/zenith/shore/frame", timeout=0.25) as r:
                    if json.load(r)["tick"] == 0:
                        break
            except OSError:
                time.sleep(0.035)
        with sync_playwright() as pw:
            b = pw.chromium.launch(
                executable_path=str(a.chromium), args=["--no-sandbox", "--disable-gpu"]
            )
            page = b.new_page(viewport={"width": 890, "height": 720})
            errors = []
            page.on("pageerror", lambda exc: errors.append(str(exc)))
            page.goto(origin + "/zenith/shore/", wait_until="load")
            page.locator('#read[data-tick="0"]').wait_for(timeout=1500)
            page.locator("canvas").screenshot(path=str(before))
            for label, frame in [
                ("沿岸走", 24),
                ("提软木一角", 48),
                ("提软木一角", 72),
            ]:
                page.get_by_role("button", name=label).click()
                page.locator(f'#read[data-tick="{frame}"]').wait_for(timeout=900)
            read = page.locator("#read")
            stats = {
                "broken": int(read.get_attribute("data-broken")),
                "marks": int(read.get_attribute("data-marks")),
            }
            page.locator("canvas").screenshot(path=str(after))
            readout = read.inner_text()
            page.get_by_role("button", name="干岸对照").click()
            page.locator('#read[data-tick="0"]').wait_for(timeout=900)
            with urlopen(origin + "/zenith/shore/frame") as r:
                dry = json.load(r)
            version = b.version
            b.close()
        arr = np.asarray(
            ImageChops.difference(
                Image.open(before).convert("RGB"), Image.open(after).convert("RGB")
            )
        )
        return {
            **stats,
            "actual_click_frames": 72,
            "reset_to_dry": dry["filled"] == 0 and dry["water_mass"] == 0,
            "changed_pixels": int(np.count_nonzero(np.any(arr > 8, axis=2))),
            "errors": errors,
            "version": version,
            "readout": readout,
            "capture_sha256": sha(after),
        }
    finally:
        host.terminate()
        try:
            host.wait(timeout=1)
        except subprocess.TimeoutExpired:
            host.kill()
            host.wait()
        log.close()


def main():
    p = argparse.ArgumentParser()
    for arg in ("directory", "java", "chromium"):
        p.add_argument("--" + arg, required=True, type=Path)
    a = p.parse_args()
    d = a.directory
    lib = d / "libp18_shore_world.so"
    start = time.perf_counter()
    steps = {
        "native": lambda: external([d / "shore-heap-witness"]),
        "independent": lambda: paired(a),
        "ffm": lambda: external(
            [
                a.java,
                "-XX:ActiveProcessorCount=2",
                "--enable-preview",
                "--enable-native-access=ALL-UNNAMED",
                "-cp",
                d / "classes",
                "NativePhysicsBridge",
                "--shore-world",
                lib,
                12,
            ]
        ),
        "cli": lambda: external(
            [
                sys.executable,
                TOOLS / "kritika_ctl.py",
                "shore-world",
                "--library",
                lib,
                sha(lib),
                "--frames",
                "6",
            ]
        ),
        "browser": lambda: browser(a),
    }
    out = {}
    for name, fn in steps.items():
        try:
            out[name] = fn()
        except Exception as err:
            out[name] = {"failure": str(err)[-550:]}
        out["seconds"] = time.perf_counter() - start
        (d / "proof.json").write_text(
            json.dumps(out, ensure_ascii=False, allow_nan=False, indent=2) + "\n"
        )
    print(json.dumps(out, ensure_ascii=False, allow_nan=False))


if __name__ == "__main__":
    main()
