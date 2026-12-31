"""【模块职责】从原始像素独立复算刀光历史残影。
【上游入口与下游输出】消费冻结收据、源码和无损像素，输出每组最大值。
【线程模型与不变量】纯只读，重算掩码，不调用采集脚本或执行证物。
【安全修改指南】保留独立参照和深度反例，射线单独消融不要求失败。
"""
from hashlib import file_digest
import json
from pathlib import Path
import sys
from zipfile import ZipFile

import numpy as np


def digest(file):
    with file.open("rb") as stream:
        return file_digest(stream, "sha256").hexdigest()


SOURCES = {
    "zenith/optics/optics_math.hlsl", "zenith/optics/temporal_math.hlsl",
    "zenith/optics/temporal_pixels.hlsl", "zenith/optics/temporal_reference.py",
    "zenith/optics/contracts.py", "zenith/optics/egl32.py", "tools/zenith_vulkan_temporal/draw.cpp",
    "tools/zenith_vulkan_temporal/p18_pass_timer.hpp",
    "tools/zenith_vulkan_temporal/fullscreen.hlsl", "engine_physics_next/zenith_bridge.h",
    "zenith/physics/vectors.hpp", "zenith/physics/motion_math.hpp",
    "engine_physics_next/zenith_motion.cpp", "zenith/physics/ribbon.hpp",
}
BUILDS = {"current.spv", "quad.spv", "motion.so", "unclipped.spv", "draw", "ribbon_history.py"}
MEMBERS = {"region", "input", "ref", "control_keys", "native_ribbon",
           "current", "current-only", "no-depth", "no-ray", "neither", "gles"}


def require(condition, message):
    if not condition:
        raise ValueError(message)


def validate_raw(raw):
    require(0 < raw.stat().st_size <= 1024 * 1024, "unbounded raw archive")
    with ZipFile(raw) as archive:
        children = archive.infolist()
        require(len(children) == len(MEMBERS), "duplicate raw members")
        require({child.filename for child in children} == {name + ".npy" for name in MEMBERS},
                "incomplete or unexpected raw members")
        require(sum(child.file_size for child in children) <= 1024 * 1024, "unbounded raw tensors")


def verify(root, frozen, build, tool, index):
    where = root / f"fixed-case-{index}"
    receipt = json.loads((where / "receipt.json").read_text())
    require(receipt["case"] == index, "bound case ordinal")
    raw = where / "raw.npz"
    validate_raw(raw)
    require(digest(raw) == receipt["raw_sha256"], "raw digest changed")
    require(set(receipt["source"]) == SOURCES, "source list changed")
    require(set(receipt["build"]) == BUILDS, "build list changed")
    require(receipt["client"] == str(frozen), "frozen input root")
    client = frozen
    for name, expected in receipt["source"].items():
        require(expected == digest(client / name), "same pinned source")
    for name, expected in receipt["build"].items():
        origin = tool if name == "ribbon_history.py" else build
        require(expected == digest(origin / name), "same built artifact")
    values = {}
    with np.load(raw, allow_pickle=False) as clip:
        region = clip["region"]
        frames = clip["input"]
        require(region.shape == (52, 80) and region.dtype == np.bool_, "authored measurement region")
        require(np.isfinite(frames).all() and np.isin(frames[..., 7], (0, 1)).all(), "finite owned pixels")
        require(frames.shape == (7, int(np.count_nonzero(region)), 8), "raw tensor footprint")
        require(np.array_equal(clip["current-only"][..., :3], frames[..., :3]), "current-only color")
        require(np.all(clip["current-only"][..., 3] == 0), "current-only weight")
        require(np.all(frames[0, :, 4:6] == 0), "first motion is zero")
        require(np.max(np.linalg.norm(frames[1:, :, 4:6], axis=2)) >= 8, "actual high speed")
        mask = frames[..., 7] > 0
        old = np.logical_or.accumulate(mask, axis=0)
        exposed = np.vstack((np.zeros_like(old[0]), old[:-1])) & ~mask
        just = mask[:-1] & ~mask[1:]
        require(np.count_nonzero(just) > 60 and np.count_nonzero(exposed) > 120, "nontrivial visibility change")
        backdrop = clip["ref"][None, ..., :3]
        contrast = np.abs(frames[..., :3] - backdrop).max(axis=2)
        greatest = np.maximum.accumulate(np.where(mask, contrast, 0), axis=0)
        for method in ["current", "no-depth", "no-ray", "neither", "gles"]:
            picture = clip[method]
            require(picture.shape == frames.shape[:2] + (4,), "same backend footprint")
            require(np.isfinite(picture).all(), "finite image")
            residual = np.abs(picture[..., :3] - backdrop).max(axis=2)
            score = (residual[exposed] / greatest[exposed]).max()
            require(np.isclose(score, receipt["local_worst"][method], rtol=1e-5, atol=1e-10),
                    "independent score matches")
            values[method] = float(score)
        require(values["current"] < .005 and values["gles"] < .005, "GV-40 strict residual")
        require(values["no-depth"] >= .005 and values["neither"] >= .005, "missing depth fails")
        require(np.max(np.abs(clip["current"] - clip["gles"])) < 3e-6, "backend pixel agreement")
        require("SwiftShader" in receipt["vulkan_device"], "SwiftShader renderer")
        values.update(roi=int(region.sum()), samples=int(exposed.sum()), new=int(just.sum()))
    return dict(pid=receipt["pid"], case=index, values=values, start=receipt["start_ns"], end=receipt["end_ns"])


def review(root, frozen, build, tool):
    results = [verify(root, frozen, build, tool, index) for index in range(3)]
    require(len({row["pid"] for row in results}) == 3, "three independent processes")
    for preceding, following in zip(results[:-1], results[1:], strict=True):
        require(preceding["start"] < preceding["end"] < following["start"], "ordered independent windows")
    return results


if __name__ == "__main__":
    roots = [Path(value).resolve(strict=True) for value in sys.argv[1:]]
    print(json.dumps(review(*roots), indent=2))
