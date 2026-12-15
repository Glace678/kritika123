"""【模块职责】逐份校验证实选择清单内的原生动画流，区分可读轨道、整骨非有限值与格式缺证。
【上游入口与下游输出】已授权只读选件清单及两套机主描述；输出完整 SHA、实际帧数和拒绝来源。
【线程模型与不变量】一次持有一个原文件；不修补 NaN、补动作或直接推断运行时缺省约定。
【安全修改指南（供人类与轻量 AI 阅读）】必须保留所有未知项和错误；仅解析轨道不能记为动态蒙皮成功。
"""

import argparse
from collections import Counter
import json
import os
from pathlib import Path
import sys
import time

import numpy as np
from p9_native_clip import animation, tree

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "model_viewer_upgrade"))

from zenith.mesh.loose import CHANNELS, LAYOUTS, calibrate, metadata, read_selected, require


def candidates(selection):
    require(selection.name == "selection.jsonl" and 0 < selection.stat().st_size <= 128 * 1024 * 1024,
            "Use the authorized archive selection")
    with selection.open(encoding="utf-8") as stream:
        for row in stream:
            entry = json.loads(row)
            if entry["kind"] == "motion" and entry["local"].endswith(".anim"):
                yield entry


def nonfinite(blob, header):
    table = tree(blob, 8246869)
    lookup = {field.name_hash: field.vec_a[0] for field in table.entries}
    remap = np.asarray(header["remapping"])
    groups = {}
    encoded = Counter()
    axes = {"rot": 10, "pos": 20, "scale": 0}
    for label, tag in CHANNELS.items():
        key = label.rsplit("_", 1)[1]
        field = header["data"][label]
        start = lookup[tag] + 4 + (16 if field["nested_count"] is not None else 0)
        width = LAYOUTS[key][0]
        frames = header["counts"]["frame"] if label.startswith("dyn_") else 1
        block = np.frombuffer(blob, dtype="<f4", offset=start, count=field["bytes"] // 4)
        tensor = block.reshape(frames, field["count"], width)
        slots = (remap >> axes[key]) & 1023
        selected = (slots >= 512) == label.startswith("dyn_")
        values = tensor[:, slots[selected] & 511]
        damaged = ~np.isfinite(values)
        if np.any(damaged):
            bits = values[damaged].view("<u4")
            encoded.update(str(hex(int(bit))) for bit in bits)
            bones = np.asarray(header["bone_table"])[selected]
            groups[label] = {"bones": bones[damaged.any(axis=(0, 2))].tolist(),
                             "components": int(damaged.sum()), "wholeVectorsOnly": bool(np.all(
                                 damaged.any(axis=-1) == damaged.all(axis=-1)))}
    return groups, encoded


def inspect(root, entry):
    begin = time.perf_counter_ns()
    result = {"sha256": entry["sha256"], "sourceBasename": Path(entry["source"]).name, "status": "REJECTED"}
    try:
        blob = read_selected(root, entry, ".anim")
        header = metadata(blob)
        bones = [{"name": bone} for bone in header["bone_table"]]
        arrays, changed, tracks = animation(blob, header, bones)
        if len(arrays) != 3 or not all(np.isfinite(values).all() for values in arrays):
            raise ValueError("Invariant violation in checked arrays")
        result.update(status="VERIFIED_RAW_CHANNELS", frames=len(arrays[0]), skeletonNames=len(bones),
                      dynamicChannels=sum(int(np.count_nonzero(mask)) for mask in changed), vectors=len(tracks))
    except (ValueError, IndexError, KeyError) as failure:
        result["reason"] = type(failure).__name__ + ": " + str(failure)
        if str(failure) == "non-finite key":
            groups, bits = nonfinite(blob, header)
            result.update(nonfiniteChannels=groups, signalBitPatterns=bits)
    result["elapsedNs"] = time.perf_counter_ns() - begin
    return result


def run(options):
    selection = options.selection.resolve(strict=True)
    root = selection.parent
    terms = calibrate(options.reference)
    seen = set()
    records = []
    aliases = 0
    for entry in candidates(selection):
        if entry["sha256"] in seen:
            aliases += 1
            continue
        seen.add(entry["sha256"])
        records.append(inspect(root, entry))
    passed = [record for record in records if record["status"] == "VERIFIED_RAW_CHANNELS"]
    require(bool(passed), "No verifiable raw animation")
    bad = Counter(row["reason"] for row in records if row["status"] == "REJECTED")
    result = {"pid": os.getpid(), "selectedUnique": len(records), "duplicateContentAliases": aliases,
              "verified": len(passed), "frames": sum(row["frames"] for row in passed), "failed": bad,
              "scope": "Bounded FE126 channel structure only; not animated mesh or original playback",
              "calibration": terms, "allRecords": records}
    with options.output.open("x", encoding="utf-8") as stream:
        json.dump(result, stream, indent=2, allow_nan=False)
        stream.write("\n")
    print(result["selectedUnique"], "unique native clips,", result["verified"], "readable and",
          result["frames"], "frames;", bad)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("selection", "reference", "output"):
        parser.add_argument("--" + name, type=Path, required=True)
    run(parser.parse_args())


if __name__ == "__main__":
    main()
