"""【模块职责】一次真实软件 Vulkan 两遍读回，与浮点64独立闭式积分和原版地图 XPath 比对。
【上下游】校验独立源摘要、用户烘焙的变体证据与明确的自有 shader/CPU ICD；没有物理机结果。
【不变量】禁用档不分配体素；主案例全体素、全像素比较；不发游戏包或改技能帧。
【修改指南】比较无雾区、截断深度、彩色暗影及透射率，不用“出来一张图”代替正确性。
"""

import argparse
import hashlib
import json
import math
from pathlib import Path
from types import SimpleNamespace
from time import monotonic
from lxml import etree
import numpy as np
from common import p18_froxel_render as renderer
from common import p18_froxel_scene as scenes
from common.p18_quest_item_sources import members


def schedule(args):
    doc = json.loads(args.schedule.read_bytes())
    root = None
    blob = args.archive.read_bytes()
    assert hashlib.sha256(blob).hexdigest() == args.archive_sha256
    with members(blob) as t:
        for entry in t:
            if entry.name == "Resource/Common/Database/MapRenderTimeInfo.xml":
                data = t.extractfile(entry).read()
                root = etree.fromstring(data, etree.XMLParser(no_network=True, resolve_entities=False))
                break
    assert hashlib.sha256(data).hexdigest() == doc["original"]["sha256"]
    native = []
    for entry in root.xpath("./MapRenderTimeInfo/item/SectorRenderInfos/item/ConditionInfos/item"):
        stage = entry.xpath("../../../../Id/@value")[0]
        sec = entry.xpath("../../SectorId/@value")[0]
        native.append(
            (
                stage,
                sec,
                entry.xpath("./MapPath/@value")[0],
                entry.xpath("./StartDateTime/@value")[0],
                entry.xpath("./EndDateTime/@value")[0],
                tuple(entry.xpath("./RepeatInfo/DayOfWeek/item/@value")),
            )
        )
    saved = [
        (r["stage"], r["sector"], r["map_path"], r["from"], r["to"], tuple(r["weekdays"]))
        for r in doc["ordered_original_conditions"]
    ]
    assert native == saved and len(native) == 34
    assert len(doc["query"]["candidates"]) == 1 and doc["query"]["status"] == "interior_candidate"
    return {
        "xpath_verified_native_rows": len(native),
        "documented_native_field_names": doc["original"]["all_element_names"],
        "registered_variants_with_loose_geometry": doc["original"]["loose_referenced_map_files"],
    }


def rays(nx, ny, aspect):
    yy, xx = np.mgrid[0:ny, 0:nx]
    x = ((xx + 0.5) / nx * 2 - 1) * aspect * 0.6
    y = ((yy + 0.5) / ny * 2 - 1) * 0.6
    v = np.stack([x, y, np.ones_like(y)], axis=-1)
    scale = np.linalg.norm(v, axis=-1)
    return v / scale[..., None], scale


def source_reference(scene):
    med = scene["medium"].astype("f8")
    lights = scene["light"].astype("f8")
    g = scene["direction_g"][..., 3].astype("f8")
    nz, ny, nx = med.shape[:3]
    h, w = scene["background_depth"].shape[:2]
    view, _ = rays(nx, ny, w / h)
    incident = scene["direction_g"][..., :3].astype("f8")
    mu = np.clip(-np.einsum("yxk,zyxk->zyx", view, incident), -1.0, 1.0)
    mie = (1 - g * g) / np.power(1 + g * g - 2 * g * mu, 1.5)
    phase = (0.22 * 0.75 * (1 + mu**2) + 0.78 * mie) / (4 * math.pi)
    j = med[..., :3] * lights[..., :3] * (phase * lights[..., 3])[..., None]
    return j, med[..., 3]


def image_reference(data, j, sigma):
    bg = data["background_depth"].astype("f8")
    h, w = bg.shape[:2]
    nz, ny, nx = sigma.shape
    near, far = map(float, data["clip"])
    edges = np.geomspace(near, far, nz + 1)
    _, path = rays(w, h, w / h)
    iy = np.floor((np.arange(h) + 0.5) * ny / h).astype(int)[:, None]
    ix = np.floor((np.arange(w) + 0.5) * nx / w).astype(int)[None, :]
    ds = (
        np.maximum(0, np.minimum(bg[None, ..., 3], edges[1:, None, None]) - edges[:-1, None, None])
        * path[None, ...]
    )
    ext = sigma[:, iy, ix]
    tau = ext * ds
    cumulative = tau.cumsum(axis=0)
    before = np.exp(-(cumulative - tau))
    after = np.exp(-cumulative)
    integral = ds.copy()
    np.divide(before - after, ext, out=integral, where=ext > 0)
    integral = np.where(ext == 0, before * ds, integral)
    rgb = np.sum(j[:, iy, ix, :] * integral[..., None], axis=0) + after[-1, ..., None] * bg[..., :3]
    return np.concatenate([rgb, after[-1, ..., None]], axis=-1)


def check_output(args, report):
    scene = scenes.authored("study")
    j, sigma = source_reference(scene)
    decoded = np.load(args.output / "coefficients.npy", allow_pickle=False)
    image = np.load(args.output / "linear.npy", allow_pickle=False)
    expected = image_reference(scene, j, sigma)
    a = float(np.max(np.abs(decoded[..., :3] - j)))
    b = float(np.max(np.abs(image - expected)))
    assert np.allclose(decoded[..., 3], sigma, atol=0) and a < 6e-5 and b < 3e-4
    assert np.all(image[:2, :5, 3] == 1) and float(image[..., 3].min()) < 0.3
    assert report["gpu_passes"] == 2 and report["hardware_gpu_measured"] is False
    return {
        "independent_max_injected_rgb_error": a,
        "independent_max_linear_rgba_error": b,
        "no_fog_pixels_preserved_alpha_one": int(np.count_nonzero(image[..., 3] == 1)),
        "visible_shadowed_cells": int(np.count_nonzero(scene["light"][..., 3] < 0.1)),
    }


def main():
    ap = argparse.ArgumentParser()
    for k in ("runner", "vertex", "inject", "resolve", "icd", "schedule", "archive", "output", "evidence"):
        ap.add_argument("--" + k, type=Path, required=True)
    for k in ("schedule-sha256", "archive-sha256"):
        ap.add_argument("--" + k, required=True)
    args = ap.parse_args()
    start = monotonic()
    original = schedule(args)
    opts = dict(vars(args), quality="study", scene=None)
    report = renderer.render(SimpleNamespace(**opts))
    opts.update(quality="off", output=args.output.parent / "off", runner=None, icd=None)
    disabled = renderer.render(SimpleNamespace(**opts))
    assert disabled["allocated_froxels"] == 0 and disabled["gpu_passes"] == 0
    result = {**report, **original, **check_output(args, report), "off_gpu_passes": 0, "physical_gpus": 0}
    result["smoke_seconds"] = round(monotonic() - start, 3)
    with args.evidence.open("x", encoding="utf8") as out:
        out.write(json.dumps(result, indent=2, ensure_ascii=False) + "\n")
    print(
        json.dumps(
            {
                k: v
                for k, v in result.items()
                if k not in ("stock_selection_context", "documented_native_field_names")
            }
        )
    )


if __name__ == "__main__":
    main()
