#!/usr/bin/env python3
# 【模块职责】校验交换骨骼、权重与动画；向用户命令行呈现原有审计和导出入口。
# 【上游入口与下游输出】当前素材工具和角色 LOD 构建器沿用 audit / write_glb 公共调用。
# 【线程模型与不变量】不修改原版目录，不猜骨骼配对，不改变顶点、动画与关节顺序。
# 【安全修改指南】改交换格式验算时保留常规网格测试、独立 GLB 内容回读。
"""Skin/animation QA on a declared viewer interchange. Unknown native encodings are never guessed.
The optional source-bound map applies checked float replacements to NEW files, never to the input.
"""

import argparse, copy, json, math, struct, sys, tempfile
from pathlib import Path, PurePosixPath
from p6_assets import Source, digest, js, key
from combat_feel_install import checked
from p6_skeleton_values import cross, diff, dot, require, skeleton, unit, vec
from p6_gltf_export import write_glb


def topology(prim, nb):
    pos = prim["positions"]
    idx = prim["indices"]
    pal = prim["palette"]
    require(0 < len(pos) <= 4000000 and len(idx) % 3 == 0 and len(idx) > 0, "invalid triangle counts")
    require(
        0 < len(pal) <= 70
        and len(set(pal)) == len(pal)
        and all(type(k) is int and 0 <= k < nb for k in pal),
        "palette over limit or invalid",
    )
    require(all(type(k) is int and 0 <= k < len(pos) for k in idx), "invalid triangle index")
    require(
        all(len(prim[k]) == len(pos) for k in ("weights", "joints", "normals")), "vertex streams differ"
    )
    sums = [[0, 0, 0] for v in pos]
    for p in pos:
        vec(p, 3)
    for i in range(0, len(idx), 3):
        a, b, c = idx[i : i + 3]
        v = cross(diff(pos[b], pos[a]), diff(pos[c], pos[a]))
        for j in (a, b, c):
            sums[j] = [x + y for x, y in zip(sums[j], v)]
    return sums


def audit_track(track, bone_count, seen, label, fix):
    bone, kind = track["bone"], track["path"]
    require(type(bone) is int and 0 <= bone < bone_count and kind in ("rotation", "translation", "scale"),
            "invalid track")
    times, values = track["times"], track["values"]
    require((bone, kind) not in seen and len(times) == len(values) > 0, "ambiguous or empty channel")
    seen.add((bone, kind))
    vec(times, len(times))
    require(times[0] >= 0 and all(x < y for x, y in zip(times, times[1:])), "non-monotonic key times")
    width = 4 if kind == "rotation" else 3
    for index, value in enumerate(values):
        vec(value, width)
        if kind != "rotation":
            continue
        rotation = unit(value) if abs(dot(value, value) - 1) > 1e-6 else value
        if index and dot(values[index - 1], rotation) < 0:
            rotation = [-component for component in rotation]
        if rotation != value:
            fix(f"{label}/{index}", values, index, rotation)


def loop_seam(track):
    first, last = track["values"][0], track["values"][-1]
    if track["path"] == "rotation":
        return 1 - abs(dot(unit(first), unit(last)))
    return math.dist(first, last)


def audit_animation_tracks(out, fix, notes):
    for animation_index, animation in enumerate(out.get("animations", [])):
        seen = set()
        for track_index, track in enumerate(animation["tracks"]):
            label = f"anim/{animation_index}/track/{track_index}"
            audit_track(track, len(out["bones"]), seen, label, fix)
            if not animation.get("loop") or len(track["values"]) <= 1:
                continue
            distance = loop_seam(track)
            if distance > 1e-3:
                notes.append({"loop_seam": [animation_index, track_index], "difference": distance})


def audit(doc):
    require(doc.get("version") == 1, "unsupported viewer interchange")
    out = copy.deepcopy(doc)
    roots, children, names = skeleton(out)
    notes = []
    edits = {}

    def fix(path, container, i, after):
        before = container[i]
        edits[path] = (before, after)
        container[i] = after

    for n, p in enumerate(out["primitives"]):
        sums = topology(p, len(out["bones"]))
        for i, (w, j, normal) in enumerate(zip(p["weights"], p["joints"], p["normals"])):
            vec(w, 4)
            vec(j, 4)
            vec(normal, 3)
            s = sum(w)
            require(
                all(type(v) is int and 0 <= v < len(p["palette"]) for v in j),
                "out-of-range palette index",
            )
            require(min(w) >= 0 and math.isfinite(s) and s > 1e-12, "negative or unusable weights")
            if abs(s - 1) > 1e-3:
                fix(f"mesh/{n}/weights/{i}", p["weights"], i, [x / s for x in w])
            if dot(normal, normal) < 1e-12:
                fix(f"mesh/{n}/normals/{i}", p["normals"], i, unit(sums[i]))
    audit_animation_tracks(out, fix, notes)
    broken = [n for n in out.get("attachmentBones", []) if n not in names]
    return (
        out,
        edits,
        {
            "bones": len(names),
            "primitives": len(out["primitives"]),
            "animations": len(out.get("animations", [])),
            "numeric_edits": len(edits),
            "warnings": notes,
            "missing_attachment_names": broken,
        },
    )


def native_output(src, dest, doc, edits):
    """Owner-exported offsets are scoped to each original hash, exact old IEEE bytes and file extension."""
    src = src.resolve(strict=True)
    dest = dest.absolute()
    require(not dest.exists(), "new output directory required")
    files = {}
    spans = {}
    mapping = doc.get("nativeMap", {})
    for label, (old, new) in edits.items():
        m = mapping[label]
        rel = key(m["file"])
        ext = PurePosixPath(rel).suffix.lower()
        require(ext == (".mesh" if label.startswith("mesh/") else ".anim"), "unexpected native type")
        if rel not in files:
            raw = checked(src, rel)
            require(raw.stat().st_size <= 128 << 20 and not raw.is_symlink(), "unexpected native source")
            data = raw.read_bytes()
            require(digest(data) == doc["sourceDigests"][rel], "source hash drift")
            files[rel] = bytearray(data)
            spans[rel] = []
        off = m["offset"]
        size = 4 * len(old)
        require(type(off) is int and 0 <= off <= len(files[rel]) - size, "out-of-range float span")
        require(not any(off < b and a < off + size for a, b in spans[rel]), "overlapping float spans")
        before = struct.pack("<" + "f" * len(old), *old)
        after = struct.pack("<" + "f" * len(new), *new)
        require(files[rel][off : off + size] == before, "old float bytes differ")
        files[rel][off : off + size] = after
        spans[rel].append((off, off + size))
    import tempfile

    dest.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=dest.parent) as t:
        tree = Path(t) / "new"
        tree.mkdir()
        receipt = {}
        for rel, buf in files.items():
            f = checked(tree, rel)
            f.parent.mkdir(parents=True, exist_ok=True)
            f.write_bytes(buf)
            receipt[rel] = {
                "before": doc["sourceDigests"][rel],
                "after": digest(buf),
                "bytes": len(buf),
                "regions": spans[rel],
            }
        (tree / "repairs.json").write_bytes(js(receipt))
        tree.rename(dest)


def inventory(path):
    s = Source(
        path,
        lambda n: (
            PurePosixPath(n.lower()).suffix in (".bone", ".mesh", ".anim", ".modelinfo")
            or PurePosixPath(n.lower()).name in ("partani.xml", "blending.xml")
        ),
    )
    try:
        from collections import Counter

        kinds = Counter()
        native_headers = Counter()
        for n, _ in s.items.values():
            ext = PurePosixPath(n.lower()).suffix
            kinds[ext] += 1
            if ext != ".mesh":
                continue
            data = s.read(n)
            if len(data) >= 4:
                native_headers[hex(struct.unpack_from("<I", data)[0])] += 1
        return {
            "format": s.meta,
            "files": dict(kinds),
            "mesh_header_counts": dict(native_headers),
            "native_wire_layout_certified": False,
        }
    finally:
        s.close()


def native_reader():
    root = Path(__file__).resolve().parents[1]
    sys.path.insert(0, str(root))
    try:
        from model_viewer_upgrade import kritika_skin_addon

        return kritika_skin_addon
    finally:
        sys.path.pop(0)


def checked_native(path, addon):
    require(
        not path.is_symlink() and path.is_file() and path.stat().st_size <= addon.MAX_BYTES,
        "not a bounded local native file",
    )
    return path.read_bytes()


def verify_native_output(args, report, mesh, source, addon):
    if not args.native_output:
        return
    dest = args.native_output.absolute()
    require(
        not dest.exists() and not dest.is_symlink() and not dest.parent.is_symlink(),
        "native output must be a new separate directory",
    )
    require(not report["missing_bone_indices"], "mesh references an unavailable parsed bone")
    current = checked_native(args.input, addon)
    fixed, edits = addon.repair_bytes(current, mesh)  # validates captured SHA and every old float
    parsed = addon.parse_mesh_bytes(fixed)
    require(not addon.repair_bytes(fixed, parsed)[1], "second repair is not idempotent")
    report["repair"] = dict(
        edits=edits,
        input_sha256=digest(source),
        output_sha256=digest(fixed),
        bytes=len(fixed),
        output_untouched_source=digest(checked_native(args.input, addon)) == digest(source),
    )
    require(report["repair"]["output_untouched_source"], "native input changed during repair")
    dest.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=dest.parent) as td:
        stage = Path(td) / "staged"
        stage.mkdir()
        (stage / args.input.name).write_bytes(fixed)
        (stage / "repair.json").write_bytes(js(report["repair"]))
        stage.rename(dest)


def scan_native(root, addon):
    rows, unsupported = {}, {}
    for path in sorted(root.rglob("*")):
        if path.is_symlink() or not path.is_file() or path.suffix.lower() not in {".mesh", ".bone"}:
            continue
        label = path.relative_to(root).as_posix()
        try:
            data = checked_native(path, addon)
            if path.suffix.lower() == ".bone":
                b = addon.parse_bone_bytes(data)
                rows[label] = {"bone_nodes": len(b["bones"]), "unknown_tail_bytes": b["tail_bytes"]}
            else:
                rows[label] = addon.inspect_mesh(addon.parse_mesh_bytes(data))
        except (ValueError, OSError) as e:
            unsupported[label] = str(e)
    return {"parsed": rows, "unsupported": unsupported, "edited": 0, "recursive_read_only": True}


def native_mesh(args):
    addon = native_reader()
    if args.input.is_dir():
        require(
            not any((args.glb, args.native_output, args.bone, args.png, args.attachment)),
            "batch mode is inventory-only",
        )
        return scan_native(args.input, addon)
    raw = checked_native(args.input, addon)
    if args.expected_sha256:
        require(
            digest(raw) == args.expected_sha256, "original mesh SHA-256 does not match the reviewed hash"
        )
    if args.input.suffix.lower() == ".bone":
        require(
            not any((args.glb, args.native_output, args.bone, args.png)),
            "bone-only inputs are read-only",
        )
        skeleton = addon.parse_bone_bytes(raw)
        skeleton["missing_attachment_names"] = sorted(
            set(args.attachment) - {b["name"] for b in skeleton["bones"]}
        )
        return skeleton
    mesh = addon.parse_mesh_bytes(raw)
    skeleton = addon.parse_bone_bytes(checked_native(args.bone, addon)) if args.bone else None
    report = addon.inspect_mesh(mesh, skeleton)
    if args.attachment:
        require(skeleton is not None, "attachment-name checks require --bone")
        report["missing_attachment_names"] = sorted(
            set(args.attachment) - {b["name"] for b in skeleton["bones"]}
        )
    if args.vertex_spans:
        report["weight_offsets"] = mesh["weight_offsets"]
        report["normal_offsets"] = mesh["normal_offsets"]
    if args.glb:
        require(not args.glb.exists() and not args.glb.is_symlink(), "GLB must be a new file")
        preview = dict(mesh, bone_tree=skeleton)
        png = checked_native(args.png, addon) if args.png else None
        data = addon.export_glb(preview, png)
        with args.glb.open("xb") as out:
            out.write(data)
        report["glb"] = {
            "bytes": len(data),
            "sha256": digest(data),
            "bind_matrix_meaning_verified": False,
        }
    verify_native_output(args, report, mesh, raw, addon)
    return report


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("input", type=Path)
    p.add_argument("--inventory", action="store_true")
    p.add_argument("--glb", type=Path)
    p.add_argument(
        "--native-mesh",
        action="store_true",
        help="inspect a known loose FE126 .Mesh/.bone, or scan a directory",
    )
    p.add_argument("--bone", type=Path)
    p.add_argument("--png", type=Path)
    p.add_argument("--expected-sha256")
    p.add_argument("--vertex-spans", action="store_true")
    p.add_argument("--attachment", action="append", default=[])
    p.add_argument("--native-source", type=Path)
    p.add_argument("--native-output", type=Path)
    a = p.parse_args()
    if a.native_mesh:
        require(
            not a.inventory and not a.native_source,
            "native parser does not accept an external source mapping",
        )
        print(js(native_mesh(a)).decode())
        return
    if any((a.bone, a.png, a.expected_sha256, a.vertex_spans, a.attachment)):
        p.error("native mesh arguments require --native-mesh")
    if a.inventory:
        print(js(inventory(a.input)).decode())
        return
    require(a.input.stat().st_size <= 128 << 20, "interchange too large")
    j = json.loads(a.input.read_bytes())
    out, edits, report = audit(j)
    if a.glb:
        write_glb(out, a.glb)
    if a.native_source or a.native_output:
        require(a.native_source and a.native_output, "both source and new output required")
        native_output(a.native_source, a.native_output, j, edits)
    print(js(report).decode())


if __name__ == "__main__":
    main()
