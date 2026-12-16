# 【模块职责】将空模型门证据和可信资源清单关联到实际骨骼锚点，明确仍缺失的外观证据。
# 【上游入口与下游输出】输入只读过门来源报告、模型和骨骼的清单及源树；只输出摘要。
# 【线程模型与不变量】逐报告解析，按唯一模型复用结果；保留每条未就绪记录，禁止降低阈值。
# 【安全修改指南】锚点有效不意味着角色不可见；后续必须单独验证动作、运行时资源与出生时序。

import argparse
from collections import Counter
from hashlib import sha256
import json
from pathlib import Path

from zenith_legacy_bones import read_bone
from zenith_linux_volume import folded, loose_bytes, require
from zenith_preload_actors import decode, virtual
from zenith_portal_provenance import describe_mesh


def pinned(path, expected):
    require(path.is_file() and path.resolve() == path.absolute(), "need an unaliased input file")
    require(0 < path.stat().st_size <= 32 << 20, "unreasonable manifest size")
    with path.open("rb") as source:
        raw = source.read((32 << 20) + 1)
    require(len(raw) <= 32 << 20 and sha256(raw).hexdigest() == expected, "manifest digest mismatch")
    return json.loads(raw, object_pairs_hook=unique)


def unique(rows):
    values = {}
    for key, value in rows:
        require(key not in values, "duplicate JSON field")
        values[key] = value
    return values


def source(assets, manifest, key):
    require(key == folded(key) and key in manifest, "missing or ambiguous source key")
    expected = manifest[key]
    require(type(expected["bytes"]) is int and 0 < expected["bytes"] <= 16 << 20, "bad source size")
    raw = loose_bytes(assets, key, expected["bytes"])
    require(len(raw) == expected["bytes"] and sha256(raw).hexdigest() == expected["sha256"], "resource changed")
    return raw


def inspect(assets, manifest, model):
    raw = source(assets, manifest, model)
    require(model.endswith(".modelinfo") and describe_mesh(raw) == "declared_empty_default_mesh",
            "not a declared empty model")
    text = decode(raw, "ModelInfo")
    require(len(text) == 2 and not len(text.find("SkeletonFilename")), "unclassified model resources")
    path = virtual(model, text.find("SkeletonFilename").get("value"))
    data = source(assets, manifest, path)
    rig = read_bone(data)
    return dict(model_sha256=sha256(raw).hexdigest(), skeleton_sha256=sha256(data).hexdigest(),
                shape=rig.evidence(), visual_binding_certified=False)


def visit(report, assets, manifest):
    require(report["formal_acceptance"] is False and report["unresolved"] == len(report["directions"]),
            "not a complete source diagnosis")
    identities = set()
    anchors = {}
    counts = Counter()
    for row in report["directions"]:
        key = tuple(row[k] for k in ("stage", "origin", "gate", "target", "arrival"))
        require(key not in identities and all(type(v) is str for v in key), "route alias")
        identities.add(key)
        found = set()
        for item in row["evidence"]:
            if item["source"] == "declared_empty_default_mesh":
                include(item, found, anchors, assets, manifest)
        require(len(found) <= row["causes"].get("entry_no_default_mesh", 0), "unexpected model count")
        counts.update(found)
    return dict(offline=True, formal_acceptance=False, unresolved=report["unresolved"], promoted=0,
                checked_anchors=anchors, direction_references=dict(counts), runtime_visibility="unverified")


def include(item, found, anchors, assets, manifest):
    key = item["model"]
    require(key not in found, "repeated model in one direction")
    if key not in anchors:
        anchors[key] = inspect(assets, manifest, key)
    require(anchors[key]["model_sha256"] == item["sha256"], "provenance changed")
    found.add(key)


def run():
    parser = argparse.ArgumentParser(description="Read-only FE124 diagnostics; never changes portal acceptance")
    for name in ("provenance", "manifest"):
        parser.add_argument("--" + name, required=True, type=Path)
        parser.add_argument("--" + name + "-sha256", required=True)
    parser.add_argument("--assets", type=Path, required=True)
    options = parser.parse_args()
    report = pinned(options.provenance, options.provenance_sha256)
    manifest = pinned(options.manifest, options.manifest_sha256)
    result = visit(report, options.assets, manifest)
    result.update(provenance_sha256=options.provenance_sha256, manifest_sha256=options.manifest_sha256)
    print(json.dumps(result, sort_keys=True))


if __name__ == "__main__":
    run()
