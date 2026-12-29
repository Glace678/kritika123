"""【模块职责】以真实 Blender 4.3.2 把私有曲率网格打成能编辑并重新导入的分簇资产。
【上游入口与下游输出】现有 refined-private.npz、明确一方绑定／可选 PNG；新建 .blend 和 GLB。
【线程模型与不变量】只处理单进程私有素材，不丢索引、四权重、UV 或独立分簇；不执行输入。
【安全修改指南】缺原版绑定不得猜测；已验证的平层一方骨架不代表库存角色或 D3D9 实机。
"""

# Blender --python does not always place this file’s directory on sys.path.
from argparse import ArgumentParser
from pathlib import Path
import re
import sys
from types import SimpleNamespace
sys.path.insert(0, str(Path(__file__).resolve().parent))

from zenith_blender_mesh import (
    data_file,
    json,
    require,
    write_receipt,
)
from zenith_blender_output import export, export_lods, lod_mode


ASSET_FIELDS = ("mesh", "bind", "texture", "normal")


def batch_input(root, row, key):
    supplied = row.get(key)
    if supplied is None:
        require(key != "mesh", "batch entry missing mesh")
        return None, None
    require(isinstance(supplied, dict) and set(supplied) == {"path", "sha256"}, "expected pinned asset input")
    path, digest = supplied["path"], supplied["sha256"]
    require(isinstance(path, str) and path.strip(), "missing batch source path")
    require(isinstance(digest, str) and re.fullmatch(r"[0-9a-f]{64}", digest), "invalid batch source SHA")
    return root / path, digest


def batch_bake(root, row):
    if "normalBake" not in row:
        return {}
    source = row["normalBake"]
    require(isinstance(source, dict) and set(source) == {"high", "size", "cage"},
            "expected high, size and cage in normalBake")
    require("normal" not in row, "choose normal or normalBake per asset")
    high, digest = batch_input(root, source, "high")
    require(high is not None, "normalBake requires a pinned high mesh")
    size, cage = source["size"], source["cage"]
    require(type(size) is int and size in (16, 32, 64, 128, 256), "unsupported bake size")
    require(type(cage) in (float, int) and 0 < cage <= 1, "invalid bake cage")
    return dict(bake_normal_from=high, bake_normal_sha256=digest, bake_size=size, bake_cage=cage)


def batch_options(manifest, output):
    raw = data_file(manifest)
    require(len(raw) <= 64 * 1024, "batch manifest too large")
    rows = json.loads(raw)
    require(isinstance(rows, list) and 1 <= len(rows) <= 16, "batch requires 1..16 entries")
    seen = set()
    entries = []
    for row in rows:
        require(isinstance(row, dict) and set(row) <= {"id", "preserve_volume", "normalBake", *ASSET_FIELDS},
                "unknown batch entry field")
        name = row.get("id")
        require(isinstance(name, str) and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,47}", name),
                "invalid batch asset ID")
        require(name.lower() not in seen, "duplicate batch asset ID")
        seen.add(name.lower())
        preserve = row.get("preserve_volume", False)
        require(type(preserve) is bool, "preserve_volume must be boolean")
        options = dict(output=output / name, preserve_volume=preserve)
        for key in ASSET_FIELDS:
            options[key], options[key + "_sha256"] = batch_input(manifest.parent, row, key)
        options.update(batch_bake(manifest.parent, row))
        entries.append((name, SimpleNamespace(**options)))
    return entries

def batch_export(opts):
    output = opts.output.resolve()
    entries = batch_options(opts.batch, output)
    output.mkdir(mode=0o700)
    rows = []
    for name, entry in entries:
        report = export(entry)
        write_receipt(entry.output / "asset-receipt.json", report)
        record = dict(id=name, glbSha256=report["glbSha256"], blendSha256=report["blendSha256"])
        if "bakedNormal" in report:
            record["bakedNormalSha256"] = report["bakedNormal"]["pngSha256"]
        rows.append(record)
    write_receipt(output / "batch-receipt.json", dict(complete=True, assets=rows))


def main():
    args = ArgumentParser(description=__doc__)
    args.add_argument("--output", type=Path, required=True)
    target = args.add_mutually_exclusive_group(required=True)
    target.add_argument("--batch", type=Path, help="Author manifest with 1..16 explicitly pinned assets.")
    target.add_argument("--mesh", type=Path)
    lod = args.add_mutually_exclusive_group()
    lod.add_argument("--static-lod", action="store_true", help="Build four guarded static textured Blender LODs.")
    lod.add_argument("--rigged-lod", action="store_true", help="Build four textured LODs without mixing weights.")
    args.add_argument("--workshop-lod-pose", type=Path,
                      help="Pinned model-space author pose JSON, with optional jointAngleLimitsDegrees.")
    args.add_argument("--workshop-lod-pose-sha256")
    args.add_argument("--workshop-lod-slots", action="store_true",
                      help="Keep two exact source materialIds across a timed rigged LOD bundle.")
    args.add_argument("--workshop-lod-texture", action="store_true",
                      help="Include verified ≤256x256 RGB(A) base color in the local LOD preview bundle.")
    args.add_argument("--preserve-volume", action="store_true",
                      help="Enable dual-quaternion volume preservation in .blend only (rigged assets).")
    for key in ASSET_FIELDS:
        if key != "mesh":
            args.add_argument("--" + key, type=Path)
        args.add_argument("--" + key + "-sha256")
    args.add_argument("--bake-normal-from", type=Path, help="SHA-pinned, same-space static author NPZ high mesh.")
    args.add_argument("--bake-normal-sha256")
    args.add_argument("--bake-size", type=int, choices=(16, 32, 64, 128, 256))
    args.add_argument("--bake-cage", type=float, help="Positive ray cage extrusion in author mesh units.")
    opts = args.parse_args(sys.argv[sys.argv.index("--") + 1:])
    require(not opts.workshop_lod_texture or lod_mode(opts), "Workshop LOD texture requires an explicit LOD mode")
    require((opts.workshop_lod_pose is None) == (opts.workshop_lod_pose_sha256 is None),
            "Provide both the author pose and its digest")
    require(opts.workshop_lod_pose is None or opts.rigged_lod, "Author pose requires --rigged-lod")
    require(not opts.workshop_lod_slots or opts.rigged_lod and opts.workshop_lod_pose is not None,
            "Author LOD dye requires a rig and exact timed pose")
    if opts.batch:
        require(all(getattr(opts, field) is None
                    for field in ("bake_normal_from", "bake_normal_sha256", "bake_size", "bake_cage")),
                "put per-asset normalBake options in the batch manifest, not next to --batch")
        require(not lod_mode(opts) and not opts.preserve_volume
                and not any(getattr(opts, key) for key in ASSET_FIELDS)
                and not any(getattr(opts, key + "_sha256") for key in ASSET_FIELDS),
                "put per-asset options in the manifest, not next to --batch")
        batch_export(opts)
        return
    require(opts.mesh_sha256 is not None, "mesh digest is required")
    if lod_mode(opts):
        export_lods(opts)
        return
    write_receipt(opts.output / "asset-receipt.json", export(opts))


if __name__ == "__main__":
    main()
