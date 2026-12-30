# 【模块职责】比较三种分块布局输出的完整 8K 诊断图，并独立检查子像素覆盖规则。
# 【上游入口与下游输出】在独立目录启动工作台导出器，读取 PNG 并输出逐网格像素和边界验证记录。
# 【线程模型与不变量】各次导出独占新文件；必须拒绝覆盖，RGB 结果与首张全图逐字节一致。
# 【安全修改指南】仅核验本机 CPU 工作台的自有校准几何，不等同原版游戏内镜头或 GPU 渲染。
"""Validate real workshop still export against two different grids and independent filters."""

from hashlib import file_digest, sha256
import argparse
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
from time import monotonic, perf_counter_ns, sleep

import numpy as np
from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from zenith.optics.tiled_photo import RESOLUTION, fitted, tile

GRIDS = ((512, 96), (727, 101), (337, 61))


def independent_subpixel_control():
    # y=0.5+0.1x crosses row 0, covering only the two samples at y=1.5.
    points = np.array([[0.0, .5, .25], [8.0, 1.3, .25], [.0, 8.0, .25]])
    scene = points[None, :, :], np.array([[0, 0]]), np.array([[8, 8]])
    actual = tile(scene, 0, 0, 1, 1)[0, 0]
    fg = np.array([.55, .34, .26])
    bg = np.array([.06, .10, .19])
    left = 1 - .5 / 8 - (1 - .1 * .5) / 7.5
    right = 1 - 1.5 / 8 - (1 - .1 * 1.5) / 7.5
    guess = np.rint((2 * bg + fg * (.84 + .16 * left) + fg * (.84 + .16 * right)) * 63.75)
    if not np.array_equal(actual, guess):
        raise RuntimeError("Subpixel linear reference differs")
    points[0, 0] = np.nan
    try:
        fitted(points, points, np.array([[0, 1, 2]]), 10, 10)
    except ValueError:
        return
    raise RuntimeError("Nonfinite geometry accepted")


def command(target, grid):
    x, y = grid
    return [sys.executable, "-B", str(ROOT / "model_viewer_upgrade" / "p9_workshop.py"),
            "--photo8k", str(target), "--photo-tile", str(x), "--photo-band", str(y), "--photo-calibration"]


def windows_peak(pid):
    import psutil

    try:
        parent = psutil.Process(pid)
        workers = [parent, *parent.children(recursive=True)]
    except psutil.NoSuchProcess:
        return None
    peaks = []
    for worker in workers:
        try:
            peaks.append(worker.memory_info().peak_wset // 1024)
        except psutil.NoSuchProcess:
            continue
    # A Windows venv launcher is only a small wrapper around the actual renderer.
    return max(peaks, default=None)


def vm_peak(pid):
    if sys.platform == "win32":
        return windows_peak(pid)
    if sys.platform != "linux":
        return None
    try:
        status = Path(f"/proc/{pid}/status").read_text(encoding="ascii")
    except FileNotFoundError:
        return None
    for line in status.splitlines():
        if line.startswith("VmHWM:"):
            return int(line.split()[1])
    return None


def wait_for_render(process):
    started = monotonic()
    peak = None
    while process.poll() is None:
        elapsed = monotonic() - started
        if elapsed > 240:
            process.kill()
            process.wait(timeout=10)
            raise RuntimeError("8K render timed out")
        if elapsed > .25:
            measured = vm_peak(process.pid)
            if measured is not None:
                peak = max(peak or 0, measured)
        sleep(.05)
    return peak


def perform(target, grid):
    env = dict(os.environ, OPENBLAS_NUM_THREADS="1")
    start = perf_counter_ns()
    with (tempfile.TemporaryFile(mode="w+t", dir=target.parent) as stdout,
          tempfile.TemporaryFile(mode="w+t", dir=target.parent) as stderr):
        process = subprocess.Popen(command(target, grid), stdout=stdout, stderr=stderr, env=env)
        maximum = wait_for_render(process)
        elapsed = perf_counter_ns() - start
        stderr.seek(0)
        if process.returncode:
            raise RuntimeError(stderr.read())
        stdout.seek(0)
        result = json.load(stdout)
    with target.open("rb") as raw:
        digest = file_digest(raw, "sha256").hexdigest()
    with Image.open(target) as image:
        image.verify()
    with Image.open(target) as image:
        if (image.format, image.mode, image.size) != ("PNG", "RGB", RESOLUTION):
            raise RuntimeError("Not exact RGB 8K")
        pixels = np.asarray(image)
    if sha256(pixels.tobytes()).hexdigest() != result["rgbSha256"]:
        raise RuntimeError("PNG differs from original render byte stream")
    result.update(pid=process.pid, elapsedNs=elapsed, sampledWorkerPeakRSSKiB=maximum,
                  pngSha256=digest, pngBytes=target.stat().st_size)
    return pixels, result


def seams(expected, actual, a, b):
    width, height = RESOLUTION
    cols = sorted(set(range(a[0], width, a[0])) | set(range(b[0], width, b[0])))
    rows = sorted({height - y for grid in (a, b) for y in range(grid[1], height, grid[1])})
    for col in cols:
        if not np.array_equal(expected[:, col - 1:col + 1], actual[:, col - 1:col + 1]):
            raise RuntimeError("Vertical seam differs")
    for row in rows:
        if not np.array_equal(expected[row - 1:row + 1], actual[row - 1:row + 1]):
            raise RuntimeError("Horizontal seam differs")
    return {"vertical": len(cols), "horizontal": len(rows)}


def verify(work):
    independent_subpixel_control()
    trials = []
    saved = None
    with tempfile.TemporaryDirectory(dir=work) as names:
        folder = Path(names)
        for idx, grid in enumerate(GRIDS):
            target = folder / "still.png"
            current, result = perform(target, grid)
            if idx == 0:
                saved = current
                failed = subprocess.run(command(target, grid), capture_output=True, timeout=15, check=False)
                with target.open("rb") as raw:
                    unchanged = file_digest(raw, "sha256").hexdigest() == result["pngSha256"]
                if not failed.returncode or not unchanged:
                    raise RuntimeError("Existing output replaced")
            else:
                result["seams"] = seams(saved, current, GRIDS[0], grid)
                if not np.array_equal(saved, current):
                    raise RuntimeError("Whole frames differ")
            target.unlink()
            trials.append(result)
    return {"scope": f"{sys.platform} CPU diagnostic workbench only, owned calibration geometry",
            "peakRSSDefinition": "largest observed individual worker peak RSS (KiB)",
            "independentSubpixelControl": True, "refusedOverwrite": True,
            "allRGBBytesMatch": True, "samplesPerPixel": 4, "trials": trials}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--work", required=True, type=Path)
    parser.add_argument("--receipt", required=True, type=Path)
    args = parser.parse_args()
    report = verify(args.work)
    with args.receipt.open("x", encoding="utf-8") as out:
        json.dump(report, out, indent=2)
    print(json.dumps(report, sort_keys=True))


if __name__ == "__main__":
    main()
