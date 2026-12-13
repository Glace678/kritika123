#!/usr/bin/env python3
"""Skin/animation QA on a declared viewer interchange. Unknown native encodings are never guessed.
The optional source-bound map applies checked float replacements to NEW files, never to the input.
"""

import argparse, copy, json, math, struct, sys, tempfile
from pathlib import Path, PurePosixPath
from p6_assets import Source, digest, js, key
from combat_feel_install import checked


def require(ok, msg):
    if not ok:
        raise ValueError(msg)


def vec(v, n):
    require(
        isinstance(v, list)
        and len(v) == n
        and all(type(x) in (float, int) and math.isfinite(x) for x in v),
        "invalid vector",
    )
    return v


def dot(a, b):
    return sum(x * y for x, y in zip(a, b))


def unit(v):
    d = math.sqrt(dot(v, v))
    require(d > 1e-12 and math.isfinite(d), "zero or invalid vector")
    return [x / d for x in v]


def cross(a, b):
    return [a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0]]


def diff(a, b):
    return [x - y for x, y in zip(a, b)]


def skeleton(doc):
    bones = doc["bones"]
    require(0 < len(bones) <= 65535, "invalid joint count")
    children = [[] for b in bones]
    roots = []
    names = set()
    for i, b in enumerate(bones):
        n = b["name"]
        p = b["parent"]
        require(isinstance(n, str) and n and n not in names, "duplicate or empty bone name")
        names.add(n)
        require(type(p) is int and -1 <= p < len(bones) and p != i, "invalid parent")
        (roots if p == -1 else children[p]).append(i)
        vec(b.get("translation", [0, 0, 0]), 3)
        unit(vec(b.get("rotation", [0, 0, 0, 1]), 4))
        vec(b.get("scale", [1, 1, 1]), 3)
        vec(b["inverseBindMatrix"], 16)
    seen = set()
    stack = roots[:]
    while stack:
        i = stack.pop()
        require(i not in seen, "hierarchy cycle")
        seen.add(i)
        stack.extend(children[i])
    require(len(seen) == len(bones), "unreachable or cyclic skin")
    return roots, children, names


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


def audit_animation_tracks(out, fix, notes):
    for n, a in enumerate(out.get("animations", [])):
        seen = set()
        for ti, t in enumerate(a["tracks"]):
            dest = t["bone"]
            kind = t["path"]
            times = t["times"]
            v = t["values"]
            require(
                type(dest) is int
                and 0 <= dest < len(out["bones"])
                and kind in ("rotation", "translation", "scale"),
                "invalid track",
            )
            require((dest, kind) not in seen and len(times) == len(v) > 0, "ambiguous or empty channel")
            seen.add((dest, kind))
            vec(times, len(times))
            require(
                times[0] >= 0 and all(x < y for x, y in zip(times, times[1:])), "non-monotonic key times"
            )
            for i, x in enumerate(v):
                vec(x, 4 if kind == "rotation" else 3)
                if kind != "rotation":
                    continue
                q = unit(x) if abs(dot(x, x) - 1) > 1e-6 else x
                if i and dot(v[i - 1], q) < 0:
                    q = [-y for y in q]
                if q != x:
                    fix(f"anim/{n}/track/{ti}/{i}", v, i, q)
            if a.get("loop") and len(v) > 1:
                distance = (
                    (1 - abs(dot(unit(v[0]), unit(v[-1]))))
                    if kind == "rotation"
                    else math.dist(v[0], v[-1])
                )
                if distance > 1e-3:
                    notes.append({"loop_seam": [n, ti], "difference": distance})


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


def pack_mesh_primitives(doc, binary):
    primitives = []
    for p in doc["primitives"]:

        def joint_palette_rows():
            result = []
            for j in p["joints"]:
                result.append([p["palette"][x] for x in j])
            return result

        js0 = joint_palette_rows()

        def normalized_weights():
            result = []
            for row in p["weights"]:
                result.append([x / sum(row) for x in row])
            return result

        attrs = {
            "POSITION": binary(p["positions"], 3, "f", 5126, "VEC3", True, 34962),
            "NORMAL": binary([unit(q) for q in p["normals"]], 3, "f", 5126, "VEC3", target=34962),
            "WEIGHTS_0": binary(normalized_weights(), 4, "f", 5126, "VEC4", target=34962),
            "JOINTS_0": binary(js0, 4, "H", 5123, "VEC4", target=34962),
        }
        for key, label, width in [("uv", "TEXCOORD_0", 2), ("smooth", "_SMOOTH_NORMAL", 3)]:
            if key not in p:
                continue
            require(len(p[key]) == len(p["positions"]), "attribute length")
            for row in p[key]:
                vec(row, width)
            attrs[label] = binary(p[key], width, "f", 5126, "VEC" + str(width), target=34962)
        primitives.append(
            {
                "attributes": attrs,
                "indices": binary([[x] for x in p["indices"]], 1, "I", 5125, "SCALAR", target=34963),
            }
        )
    return primitives


def pack_animation_channels(doc, binary):
    anims = []
    for a in doc.get("animations", []):
        channels = []
        samplers = []
        for t in a["tracks"]:
            inp = binary([[x] for x in t["times"]], 1, "f", 5126, "SCALAR", True)
            k = 4 if t["path"] == "rotation" else 3
            out = binary(t["values"], k, "f", 5126, "VEC" + str(k))
            channels.append({"sampler": len(samplers), "target": {"node": t["bone"], "path": t["path"]}})
            samplers.append({"input": inp, "output": out, "interpolation": "LINEAR"})
        if channels:
            anims.append({"name": a.get("name", ""), "samplers": samplers, "channels": channels})
    return anims


def write_glb_container(path, data, buf):
    b = json.dumps(data, separators=(",", ":"), ensure_ascii=False, allow_nan=False).encode()
    b += b" " * (-len(b) % 4)
    buf += bytes(-len(buf) % 4)
    require(not path.exists(), "refuse to overwrite an existing GLB")
    path.write_bytes(
        struct.pack("<4sIIII", b"glTF", 2, 28 + len(b) + len(buf), len(b), 0x4E4F534A)
        + b
        + struct.pack("<II", len(buf), 0x004E4942)
        + buf
    )


def write_glb(doc, path):
    """glTF 2.0: per-mesh local palette indices expand into a shared skin; data is 4-byte aligned."""
    nodes = []
    roots, children, _ = skeleton(doc)
    buf = bytearray()
    views = []
    access = []

    def binary(rows, n, fmt, ctype, typ, lmm=False, target=None):
        while len(buf) % 4:
            buf.append(0)
        start = len(buf)
        for row in rows:
            buf.extend(struct.pack("<" + fmt * n, *row))
        view = {"buffer": 0, "byteOffset": start, "byteLength": len(buf) - start}
        if target:
            view["target"] = target
        views.append(view)
        acc = {"bufferView": len(views) - 1, "componentType": ctype, "count": len(rows), "type": typ}
        if lmm:
            acc.update(min=[min(a) for a in zip(*rows)], max=[max(a) for a in zip(*rows)])
        access.append(acc)
        return len(access) - 1

    for i, b in enumerate(doc["bones"]):
        node = {
            "name": b["name"],
            "translation": b.get("translation", [0, 0, 0]),
            "rotation": unit(b.get("rotation", [0, 0, 0, 1])),
            "scale": b.get("scale", [1, 1, 1]),
        }
        if children[i]:
            node["children"] = children[i]
        nodes.append(node)
    primitives = pack_mesh_primitives(doc, binary)
    require(primitives, "empty mesh")
    ibm = binary([b["inverseBindMatrix"] for b in doc["bones"]], 16, "f", 5126, "MAT4")
    anims = pack_animation_channels(doc, binary)
    bone_count = len(nodes)
    if len(roots) > 1:
        parent = len(nodes)
        nodes.append({"name": "SkinRoot", "children": roots})
        roots = [parent]
    mesh = len(nodes)
    nodes.append({"name": "Preview", "mesh": 0, "skin": 0})
    data = {
        "asset": {"version": "2.0", "generator": "Kritika P6 interchange exporter"},
        "scene": 0,
        "scenes": [{"nodes": roots + [mesh]}],
        "nodes": nodes,
        "meshes": [{"primitives": primitives}],
        "skins": [{"joints": list(range(bone_count)), "skeleton": roots[0], "inverseBindMatrices": ibm}],
        "accessors": access,
        "bufferViews": views,
        "buffers": [{"byteLength": len(buf)}],
    }
    if anims:
        data["animations"] = anims
    write_glb_container(path, data, buf)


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
            if ext == ".mesh":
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
