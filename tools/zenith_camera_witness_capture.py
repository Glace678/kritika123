"""【模块职责】通过正式 C 接口采集四路屏幕相机弹簧的完整二进制轨迹。
【上游入口与下游输出】新的本地 Makefile 编译、显式挑战值、三个进程的原样数据。
【线程模型与不变量】不载入第三方产物；全局冲量以时钟刻度拆步，不在帧尾伪造峰值。
【安全修改指南】仅视觉诊断；不要改变相机产品或把数据自报当作独立验收。
"""

import argparse
import ctypes
from hashlib import file_digest, sha256
import json
import multiprocessing
import os
from pathlib import Path
import struct
import subprocess
import time

from zenith_physics import PHYSICS_RELEASE_NAME
from zenith_physics_motion import spring

ROOT = Path(__file__).resolve().parents[1]
HEADER = struct.Struct("<8s32s32s32sBI")
ROW = struct.Struct("<4H12d")
FRAME_RATES = (30, 60, 144, 240)
EVENTS = (37, 113, 271, 601)
MAGIC = b"ZCAM22V1"


def fingerprint(path):
    with path.open("rb") as handle:
        return file_digest(handle, "sha256").hexdigest()


def source_files():
    names = set()
    for directory in ("engine_physics_next", "zenith/physics", "native_runtime_bridge/camera_director"):
        files = (ROOT / directory).rglob("*")
        for path in files:
            if path.is_file() and (path.suffix in (".h", ".hpp", ".cpp") or path.name == "Makefile"):
                names.add(path.relative_to(ROOT).as_posix())
    names.update(("tools/zenith_physics.py", "tools/zenith_physics_motion.py",
                  "tools/zenith_camera_witness_capture.py"))
    return {name: fingerprint(ROOT / name) for name in sorted(names)}


def origin(files):
    data = json.dumps(files, sort_keys=True, separators=(",", ":")).encode("ascii")
    return sha256(data).hexdigest()


def track(challenge, slot, trial, block):
    raw = sha256(challenge + bytes((slot, trial, block))).digest()
    scale = ((.12, .18, .15, .044), (2.8, 2.2, 1.6, .65))
    bounds = scale[1]
    if block == 0:
        bounds = scale[0]
    output = []
    for axis, maximum in enumerate(bounds):
        start = 2 * axis
        ratio = int.from_bytes(raw[start:start + 2], "little") / 65535
        sign = (-1) ** (trial + axis + block)
        output.append(sign * maximum * (.22 + .78 * ratio))
    return output


def record(handle, native, challenge, slot, trial, rate):
    state = track(challenge, slot, trial, 0) + track(challenge, slot, trial, 1)
    marks = sorted(set(range(0, 721, 720 // rate)) | set(EVENTS))
    kicks = {tick: track(challenge, slot, trial, index + 2) for index, tick in enumerate(EVENTS)}
    for start, end in zip(marks, marks[1:]):
        step = {"state": state, "kick": kicks.get(start, [0.] * 4), "seconds": (end - start) / 720.}
        result = spring(native, step)
        state = result["state"]
        handle.write(ROW.pack(trial, rate, start, end, *state, *result["signed_peak_per_channel"]))


def sample(directory, nonce, slot, build_report):
    manifest = build_report
    library = directory / "compiled" / PHYSICS_RELEASE_NAME
    digest = fingerprint(library)
    if digest != manifest["library_sha256"]:
        raise ValueError("Private cold build no longer matches")
    run = directory / f"run-{slot}.bin"
    with run.open("xb") as handle:
        handle.write(HEADER.pack(MAGIC, nonce, bytes.fromhex(manifest["source_sha256"]),
                                 bytes.fromhex(digest), slot, os.getpid()))
        native = ctypes.CDLL(str(library))
        for trial in range(3):
            for rate in FRAME_RATES:
                record(handle, native, nonce, slot, trial, rate)


def write(path, data):
    with path.open("x", encoding="utf-8") as report:
        json.dump(data, report, sort_keys=True, indent=2, allow_nan=False)
        report.write("\n")


def build(directory):
    sources = source_files()
    start = time.monotonic_ns()
    target = directory / "compiled"
    recipe = ["make", "-j1", "-C", str(ROOT / "engine_physics_next"), "ultra", f"OUT={target.as_posix()}"]
    with (directory / "build.log").open("xb") as log:
        subprocess.run(recipe, check=True, stdout=log, stderr=subprocess.STDOUT)
    if sources != source_files():
        raise ValueError("Source changed during native build")
    library = target / PHYSICS_RELEASE_NAME
    report = {"inputs": sources, "source_sha256": origin(sources),
              "library_sha256": fingerprint(library), "command": recipe, "build_start_ns": start,
              "build_end_ns": time.monotonic_ns(), "build_log_sha256": fingerprint(directory / "build.log")}
    write(directory / "build.json", report)
    return report


def run_one(directory, challenge, slot, compiled):
    start = time.monotonic_ns()
    args = (directory, bytes.fromhex(challenge), slot, compiled)
    worker = multiprocessing.get_context("spawn").Process(target=sample, args=args)
    worker.start()
    try:
        worker.join(timeout=60)
        if worker.is_alive():
            worker.kill()
            worker.join()
            raise RuntimeError(f"Camera lane {slot} timed out")
        if worker.exitcode != 0:
            raise RuntimeError(f"Camera lane {slot} failed with {worker.exitcode}")
        pid = worker.pid
    finally:
        worker.close()
    raw = directory / f"run-{slot}.bin"
    return {"slot": slot, "pid": pid, "start_ns": start, "end_ns": time.monotonic_ns(),
            "sha256": fingerprint(raw), "size": raw.stat().st_size}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--challenge", required=True)
    args = parser.parse_args()
    if len(args.challenge) != 64 or bytes.fromhex(args.challenge).hex() != args.challenge:
        parser.error("Use a fresh 32-byte lowercase hex challenge")
    args.output = args.output.resolve()
    args.output.mkdir()
    compiled = build(args.output)
    rows = [run_one(args.output, args.challenge, slot, compiled) for slot in range(3)]
    write(args.output / "runs.json", {"challenge": args.challenge, "runs": rows})


if __name__ == "__main__":
    main()
