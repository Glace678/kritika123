"""【模块职责】从各轮真实原始文件重算几何、浏览器、Blender、动画证据及所有分位数。
【上游入口与下游输出】指定独立运行目录；输出运行 SHA、完整分布和不可达到的保守硬门槛。
【线程模型与不变量】轮次逐档完整，拒绝重复 PID、空样本或摘要超出来源；不复制私有几何或图片。
【安全修改指南（供人类与轻量 AI 阅读）】不能以一项数学或软件像素通过替代真实游戏画质验收。
"""

import argparse
import hashlib
import json
from pathlib import Path
import statistics
import sys

import numpy as np
from PIL import Image

THIS = Path(__file__).resolve()
sys.path.insert(0, str(THIS.parents[1]))

from zenith.mesh.qem8 import plane_quadrics

MODELS = ("F_Rogue", "M_Warrior")
PERCENTILES = (50, 95, 99, 100)


def require(value, detail):
    if not value:
        raise ValueError(detail)


def checksum(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def read(path):
    require(path.is_file() and not path.is_symlink() and 0 < path.stat().st_size < 10 * 1024 * 1024,
            "Unexpected private receipt file")
    data = json.loads(path.read_text(encoding="utf-8"))
    data["receiptSha256"] = checksum(path)
    return data


def run_group(paths):
    data = [read(path) for path in paths]
    require(len(data) >= 3, "Need three completed cold runs")
    pids = [row["pid"] for row in data]
    require(all(type(pid) is int and pid > 0 for pid in pids) and len(pids) == len(set(pids)), "Repeated PID")
    return data


def quantiles(values):
    require(all(type(value) is int and value > 0 for value in values) and len(values) > 0, "Missing raw times")
    ordered = sorted(values)
    return {str(point): ordered[(len(values) * point - 1) // 100] for point in PERCENTILES}


def range_summary(values):
    return {"minimum": min(values), "median": statistics.median(values), "maximum": max(values)}


def distribution(series):
    per_run = [quantiles(samples) for samples in series]
    spread = {}
    for point in PERCENTILES:
        spread[str(point)] = range_summary([row[str(point)] for row in per_run])
    return {"samplesNs": series, "perRunNs": per_run, "rangesNs": spread}


def math_results(directory):
    runs = run_group(sorted(directory.glob("*.json")))
    seeds = {row["seed"] for row in runs}
    require(len(seeds) == len(runs), "Repeated seed")
    oct16 = [row["oct16"] for row in runs]
    edt = [row["edt"] for row in runs]
    require(all(row["directions"] == 100000 and row["maxDegrees"] < .045 for row in oct16), "Oct angular gate")
    require(all(row["oct8x2NegativeMaxDegrees"] > .045 for row in oct16), "Missing eight-bit negative")
    require(all(row["maxAbsolutePx"] == 0.0 and row["pixels"] > 55_000 for row in edt), "EDT pixel gate")
    blocks = [row["samplesNs"] for row in runs]
    performance = {key: distribution([block[key] for block in blocks]) for key in blocks[0]}
    spheres = []
    for row in runs:
        spheres.extend(row["sphere"])
    mean_radii = [r["cotangent"]["meanDriftPct"] for r in spheres]
    return {"runs": runs, "timing": performance, "totalEdtPixelsBruteForce": sum(row["pixels"] for row in edt),
            "maxOctSixteenDegrees": max(row["maxDegrees"] for row in oct16),
            "maxFloat32RoundTripDegrees": max(row["softwareShaderFloat32MaxDegrees"] for row in oct16),
            "allSphereMeansUnderPoint05Pct": all(error < .05 for error in mean_radii)}


def browser_results(directory):
    runs = run_group(sorted(directory.glob("*.json")))
    for row in runs:
        viewer = row["mesh"]
        require(viewer["gpu"]["error"] == 0 and viewer["gpu"]["pixels"] > 1000, "WebGL failed")
        require(viewer["gpu"]["octType"] == 5122 and viewer["gpu"]["octNormalized"], "No SNORM16 vertex data")
        require(viewer["source"] != viewer["croppedRefined"] and row["httpChecks"] >= 6, "Missing geometry effect")
        optics = viewer["optics"]
        require(len(set(optics.values())) == 4, "No independent dye or lens effect")
        require(len(viewer["samplesNs"]) == 60, "Missing browser timings")
        require(row["face"]["angles"]["-180"] == row["face"]["angles"]["180"], "Azimuth seam differs")
        require(row["face"]["angles"]["-51"] != row["face"]["angles"]["51"], "Lighting remains static")
        pose = row["pose"]
        require(pose is not None and len(set(pose.values())) == 3, "Pose view unavailable")
    return {"scope": "Headless Chromium with enabled sandbox, software ANGLE/SwiftShader, not D3D9/game",
            "runs": runs, "timing": distribution([row["mesh"]["samplesNs"] for row in runs])}


def recovered_browser(directory, motion):
    runs = run_group(sorted(directory.glob("*.json")))
    before = motion["perColdProcess"][0]["motion"]
    for row in runs:
        require(row["chromiumSandbox"] and row["sourceMotionFrames"] == before["frames"], "Wrong archive motion")
        require(row["sourceSha256"] == before["sourceSha256"], "Different browser source assets")
        require(row["pixelAudit"]["error"] == 0 and row["pixelAudit"]["pixels"] > 1000, "Archive frame not drawn")
        require(len({row["original"], row["differentFrame"], row["refined"]}) == 3, "Frame change unproven")
    require(len({row["original"] for row in runs}) == 1, "Recovered first-frame pixel drift")
    return {"perColdProcess": runs, "timing": distribution([row["samplesNs"] for row in runs])}


def lod_results(directory, tag):
    runs = run_group(sorted(directory.glob(tag + "-*/geometry-report.json")))
    sha = {row["sha256"] for row in runs}
    require(len(sha) == 1, "LOD model differs across processes")
    require(all(len(row["lod"]) == 4 for row in runs), "Incomplete LOD")
    levels = []
    for level in range(4):
        current = [row["lod"][level] for row in runs]
        require(len({row["triangles"] for row in current}) == 1, "Nondeterministic triangle count")
        require(all(row["quadricDimensions"] == 9 and row["exactPinnedPositions"] for row in current),
                "Mesh did not preserve 8D/lock conditions")
        first = current[0]
        acmr = first["cache"]["32"]["output"]
        acmr_floor = first["boneClusters"]["maxVertices"] / first["triangles"]
        stop = first["fixedTopologyFaceLowerBound"] > first["targetTriangles"]
        levels.append({"triangles": first["triangles"], "target": first["targetTriangles"],
                       "floor": first["fixedTopologyFaceLowerBound"], "impossibleWithCurrentPins": stop,
                       "acmr32": acmr, "acmr32UnderPoint68": acmr < .68,
                       "uniqueVerticesPerTriangleFloor": acmr_floor,
                       "timingsNs": range_summary([row["elapsedNs"] for row in current])})
    return {"perColdProcess": runs, "levels": levels}


def image_pixels(path):
    with Image.open(path) as source:
        image = np.asarray(source.convert("RGB"), dtype=np.int16)
    require(image.shape == (780, 1440, 3), "Wrong render dimensions")
    edges = np.concatenate((image[0], image[-1], image[:, 0], image[:, -1]))
    background = np.median(edges, axis=0)
    changed = np.linalg.norm(image - background, axis=2) > 25
    left, right = int(changed[:, :720].sum()), int(changed[:, 720:].sum())
    require(min(left, right) > 10_000, "Blank Blender pane")
    return [left, right]


def blender_results(first, repeats, tag):
    paths = [first / tag / "comparison-private.json"]
    paths.extend(sorted(repeats.glob(tag + "-*/compare-private.json")))
    runs = run_group(paths)
    for row, path in zip(runs, paths):
        render = path.with_suffix(".png")
        require(row["version"] == "4.3.2" and row["engine"] == "CYCLES", "Wrong Blender backend")
        require(checksum(render) == row["pngSha256"], "Render changed")
        row["nonBackgroundPixelsByPane"] = image_pixels(render)
    return {"perColdProcess": runs, "renderNs": range_summary([row["renderNs"] for row in runs])}


def motion_results(paths):
    runs = run_group(paths)
    for state in ("source", "refined"):
        require(len({row[state]["positionFramesSha256"] for row in runs}) == 1, "Motion frame drift")
        require(all(row[state]["maxSeamGapSourceUnits"] <= 1e-12 for row in runs), "Seam gap")
        require(all(len(row[state]["samplesNs"]) == row["motion"]["frames"] for row in runs), "Missed frames")
    timing = {}
    for state in ("source", "refined"):
        timing[state] = distribution([row[state]["samplesNs"] for row in runs])
    return {"perColdProcess": runs, "timing": timing}


def dual_quaternion_results(directory, browser):
    runs = run_group(sorted(directory.glob("*.json")))
    for row in runs:
        pairs = row["control"]
        require(pairs["nonrigidRejected"] and pairs["signError"] < 1e-12, "DQS negative control was lost")
        require(pairs["dqsMaxRadiusDrift"] < 1e-12 and pairs["lbsRadius"] < .2, "Twist reference changed")
        for name in ("original", "refined"):
            steps = row[name]["originalSourceUnitsDifferences"]
            require(all(item["exactSeamGap"] <= 1e-12 for item in steps), "DQS seam separated")
    if browser:
        for row in browser["perColdProcess"]:
            optical = row["rigidComparison"]
            require(optical["lbs"] != optical["dqs"], "Real DQS pixels did not change")
    timings = {}
    for label in ("original", "refined"):
        for mode in ("dqsSamplesNs", "lbsSamplesNs"):
            timings[label + ":" + mode] = distribution([row[label][mode] for row in runs])
    return {"perColdProcess": runs, "timing": timings}


def contour_results(folder, tag):
    runs = run_group(sorted(folder.glob(tag + "-*.json")))
    reference = runs[0]["samples"]
    require(len(reference) == 12 and all(len(row["samples"]) == 12 for row in runs), "Missing viewpoints")
    for index, record in enumerate(reference):
        for run in runs:
            current = run["samples"][index]
            require(current["viewDegrees"] == record["viewDegrees"], "Different contour projection")
            require(current["source"] == record["source"] and current["refined"] == record["refined"],
                    "Nondeterministic raster contour")
    times = []
    for row in runs:
        times.append([sample["rasterNs"] for sample in row["samples"]])
    elapsed = distribution(times)
    return {"perColdProcess": runs, "timing": elapsed,
            "actualTurnReduction": range_summary([row["p95TurnReduction"] for row in reference]),
            "viewsWithLargerP95Turn": sum(row["p95TurnReduction"] < 0 for row in reference)}


def algebra():
    # Same position, but false UV coordinates create a nonzero generalized quadratic error.
    section = np.array([[[0., 0., 0., 0., 0., 1., 0., 0.],
                         [1., 0., 0., 0., 0., 1., 1., 0.],
                         [0., 1., 0., 0., 0., 1., 0., 1.]]])
    form = plane_quadrics(section)[0]
    good = np.r_[section[0].mean(axis=0), 1.]
    bad = good.copy()
    bad[6] += 1.0
    first = float(good @ form @ good)
    wrong = float(bad @ form @ bad)
    require(abs(first) <= 1e-12 and wrong >= .49 and form.shape == (9, 9), "UV not part of 8D metric")
    return {"trianglePlaneError": first, "samePositionWrongUvPenalty": wrong}


def build(options):
    data = {"scope": "Private model geometry: no native replacement, face art replication or GPU claim",
            "math": math_results(options.math), "browser": browser_results(options.browser), "quadrics": algebra()}
    data["lod"] = {tag: lod_results(options.lod, tag) for tag in MODELS}
    data["blender"] = {tag: blender_results(options.blender, options.blender_repeats, tag) for tag in MODELS}
    if options.contours:
        data["silhouetteSample"] = {tag: contour_results(options.contours, tag) for tag in MODELS}
    if options.lock_control:
        control = json.loads(options.lock_control.read_text(encoding="utf-8"))
        require(control["exactBoundaryDrift"] == 0 and control["materials"] == 2, "Lost material or boundary")
        require(control["actual"] == control["irreducible"] > control["hardTarget"], "Unsafe low-target witness")
        data["syntheticMaterialSeamControl"] = dict(control, receiptSha256=checksum(options.lock_control))
    data["ownerMotion"] = {tag: motion_results(sorted(options.motion.glob(tag + "-*.json"))) for tag in MODELS}
    data["recoveredMotion"] = motion_results(sorted(options.loose.glob("*.json")))
    if options.recovered_browser:
        data["recoveredBrowser"] = recovered_browser(options.recovered_browser, data["recoveredMotion"])
    if options.dqs:
        data["dualQuaternion"] = dual_quaternion_results(options.dqs, data.get("recoveredBrowser"))
    if options.uv_negative:
        data["overlappingUvNegative"] = read(options.uv_negative)
    require(all(row["mismatchedSkeletonRejected"] for row in data["recoveredMotion"]["perColdProcess"]),
            "Missing wrong-skeleton controls")
    with options.output.open("x", encoding="utf-8") as stream:
        json.dump(data, stream, indent=2, allow_nan=False, ensure_ascii=False)
        stream.write("\n")
    print("Verified:", data["math"]["totalEdtPixelsBruteForce"], "EDT pixels;",
          data["math"]["maxOctSixteenDegrees"], "° max; parts:", sorted(data))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("math", "browser", "lod", "blender", "blender-repeats", "motion", "loose", "output"):
        parser.add_argument("--" + name, type=Path, required=True)
    parser.add_argument("--contours", type=Path)
    parser.add_argument("--lock-control", type=Path)
    parser.add_argument("--recovered-browser", type=Path)
    parser.add_argument("--dqs", type=Path)
    parser.add_argument("--uv-negative", type=Path)
    build(parser.parse_args())


if __name__ == "__main__":
    main()
