# 【模块职责】适配已知松散 FE126 网格和骨骼的解析、零法线修整及 GLB 导出。
# 【上游入口与下游输出】独立查看器通过 install 接入 parse_mesh_bytes 等；返回校验后的字节、索引、蒙皮或 GLB。
# 【线程模型与不变量】调用线程同步；未知绑定段不推断，无认证逆绑定矩阵时只提供预览。
# 【安全修改指南（供人类与轻量 AI 阅读）】改流布局或分区先跑 python3 model_viewer_upgrade/test_kritika_skin_addon.py。
"""Standalone KritikaModelViewer adapter for the documented loose FE126 layout.

No protected archive access. Unclassified bind blocks are retained as metadata;
a GLB without independently supplied transforms is explicitly a skin preview.
"""

from collections import Counter
from hashlib import sha256
import json
import math
import struct
from typing import Optional


MAGIC = 0x000FE126
SECTION = bytes.fromhex("3c3942000000000000000000")
SKIN = 0x0248A257
MAX_BYTES = 128 << 20
MAX_JOINTS = 65535
LIMIT = 70


class NativeLayoutError(ValueError):
    pass


def require(ok, detail):
    if not ok:
        raise NativeLayoutError(detail)


class Cursor:
    def __init__(self, data, offset=0):
        self.data, self.off = data, offset

    def take(self, n):
        require(n >= 0 and n <= len(self.data) - self.off, f"truncated at 0x{self.off:x}")
        a = self.off
        self.off += n
        return self.data[a : self.off]

    def read(self, fmt):
        shape = struct.Struct("<" + fmt)
        return shape.unpack(self.take(shape.size))

    def mark(self):
        require(self.take(12) == SECTION, f"unrecognized separator at 0x{self.off - 12:x}")

    def has_marker(self, offset=None):
        p = self.off if offset is None else offset
        return self.data[p : p + 12] == SECTION

    def text(self):
        (n,) = self.read("I")
        require(0 < n <= 65536 and n % 2 == 0, "unsupported UTF-16LE name length")
        try:
            name = self.take(n).decode("utf-16-le").rstrip("\0")
        except UnicodeError as e:
            raise NativeLayoutError("invalid UTF-16LE name") from e
        require(name and "\0" not in name, "invalid embedded NUL in name")
        return name

    def floats(self, n):
        v = self.read(f"{n}f")
        require(all(math.isfinite(x) for x in v), f"non-finite float at 0x{self.off - 4 * n:x}")
        return v


def validate_size(data):
    require(isinstance(data, bytes) and 4 <= len(data) <= MAX_BYTES, "invalid asset size")
    require(struct.unpack_from("<I", data)[0] == MAGIC, "not documented dynamic FE126")


def indices(cur, nv, ni):
    cur.mark()
    if nv > 65535:
        wide = cur.has_marker(cur.off + ni * 4)
        narrow = cur.has_marker(cur.off + ni * 2)
        require(wide != narrow, "ambiguous index element width")
        fmt = "I" if wide else "H"
    else:
        fmt = "H"
    result = list(cur.read(f"{ni}{fmt}"))
    require(max(result) < nv, "index outside vertex array")
    return result, 32 if fmt == "I" else 16


def stream(cur, width, count):
    cur.mark()
    start = cur.off
    fmt = struct.Struct("<" + ("f" * width))
    data = list(fmt.iter_unpack(cur.take(fmt.size * count)))
    require(
        all(math.isfinite(x) for row in data for x in row), f"non-finite vertex field at 0x{start:x}"
    )
    return data, start


def colour_block(cur, count):
    cur.mark()
    # The supplied layout names, but does not type, this optional section.
    # Skip only a unique conventional 4-byte RGBA or 16-byte float RGBA extent.
    candidates = [n for n in (4, 16) if cur.has_marker(cur.off + n * count)]
    require(len(candidates) == 1, "unverified vertex colour extent")
    cur.take(candidates[0] * count)
    return candidates[0]


def skin_stream(cur, count):
    cur.mark()
    joints, weights, offsets = [], [], []
    for k in range(count):
        kind, version, reserved, n = cur.read("4I")
        require((kind, version, reserved) == (SKIN, 1, 0), f"unknown skin record revision at vertex {k}")
        require(1 <= n <= 4, f"unsupported influence count at vertex {k}: {n}")
        cur.mark()
        ji = cur.read(f"{n}I")
        require(max(ji) < MAX_JOINTS and len(set(ji)) == n, f"invalid joint indices at vertex {k}")
        cur.mark()
        offsets.append(cur.off)
        w = cur.floats(n)
        require(min(w) >= 0 and sum(w) > 0, f"negative weight or zero weight sum at vertex {k}")
        joints.append(ji)
        weights.append(w)
    cur.mark()
    return joints, weights, offsets


def parse_mesh_bytes(data: bytes) -> dict:
    """Original viewer keys plus FE126 skin, absolute weight offsets, and raw-tail metadata."""
    validate_size(data)
    cur = Cursor(data, 0x38)
    name = cur.text()
    nv, ni, col, pos, nrm, tan, uv1, uv2, sk = cur.read("9I")
    require(
        0 < nv <= 2_000_000 and nv <= len(data) // 12 and 0 < ni <= len(data) // 2 and ni % 3 == 0,
        "counts not plausible for this file",
    )
    require(
        pos == 1 and all(v in (0, 1) for v in (col, nrm, tan, uv1, uv2, sk)), "unsupported vertex flags"
    )
    # Real loose FE126 player meshes carry a 4-byte uint32 between the 9-uint32 header and the index marker.
    extra_header_u32 = None
    if not cur.has_marker() and cur.has_marker(cur.off + 4):
        (extra_header_u32,) = cur.read("I")
    ix, ix_bits = indices(cur, nv, ni)
    colour_bytes = colour_block(cur, nv) if col else None
    positions, _ = stream(cur, 3, nv)
    normals, normal_start = stream(cur, 3, nv) if nrm else ([], None)
    if tan:
        stream(cur, 4, nv)
    uvs = stream(cur, 2, nv)[0] if uv1 else []
    if uv2:
        stream(cur, 2, nv)
    j, w, o = skin_stream(cur, nv) if sk else ([], [], [])
    require(not sk or len(data) > cur.off, "empty binding block")
    return {
        "name": name,
        "format": MAGIC,
        "vertex_count": nv,
        "triangle_count": ni // 3,
        "has_uv": bool(uv1),
        "positions": positions,
        "normals": normals,
        "uvs": uvs,
        "indices": ix,
        "bbox_min": [min(x) for x in zip(*positions)],
        "bbox_max": [max(x) for x in zip(*positions)],
        "has_skin": bool(sk),
        "joints": j,
        "weights": w,
        "weight_offsets": o,
        "normal_offsets": [normal_start + 12 * i for i in range(nv)] if nrm else [],
        "binding_block": {
            "offset": cur.off,
            "bytes": len(data) - cur.off,
            "matrix_semantics_certified": False,
        },
        "colour_element_bytes": colour_bytes,
        "index_element_bits": ix_bits,
        "extra_header_u32": extra_header_u32,
        "snapshot_sha256": sha256(data).hexdigest(),
        "snapshot_bytes": len(data),
        "_p6_native_layout": True,
    }


def parse_bone_bytes(data: bytes) -> dict:
    """Read known name/matrix/parent triples; do not infer five header fields or tail semantics."""
    validate_size(data)
    cur = Cursor(data)
    header = cur.read("5I")
    bones = []
    while cur.has_marker():
        prefix = cur.off
        # A tagged extension may follow the proven triples. Only a plausible UTF-16
        # length starts a known record. Once recognized, truncation is an error.
        if len(data) - prefix < 16:
            raise NativeLayoutError("truncated bone record")
        (n,) = struct.unpack_from("<I", data, prefix + 12)
        if not (0 < n <= 65536 and n % 2 == 0):
            break
        cur.mark()
        name = cur.text()
        cur.mark()
        matrix = cur.floats(16)
        cur.mark()
        (parent,) = cur.read("i")
        bones.append({"name": name, "parent": parent, "matrix": matrix, "offset": prefix})
        require(len(bones) <= MAX_JOINTS, "too many bones")
    require(bones and len({b["name"] for b in bones}) == len(bones), "no unique bone names")
    n = len(bones)
    require(any(b["parent"] == -1 for b in bones), "no root joint")
    for i, b in enumerate(bones):
        require(-1 <= b["parent"] < n and b["parent"] != i, "bone parent outside parsed records")
    verified = set()
    for i in range(n):
        chain = set()
        p = i
        while p != -1 and p not in verified:
            require(p not in chain, "cycle in parsed bone parents")
            chain.add(p)
            p = bones[p]["parent"]
        verified.update(chain)
    return {
        "header": header,
        "bones": bones,
        "tail_offset": cur.off,
        "tail_bytes": len(data) - cur.off,
        "matrix_semantics_certified": False,
        "all_fields_certified": False,
    }


def normal_len(v):
    return math.hypot(*v)


def normal_replacements(mesh, zero):
    accum = {i: [0.0, 0.0, 0.0] for i in zero}
    pos = mesh["positions"]
    ix = mesh["indices"]
    for j in range(0, len(ix), 3):
        a, b, c = ix[j : j + 3]
        if not ({a, b, c} & zero):
            continue
        u, v = [pos[b][k] - pos[a][k] for k in range(3)], [pos[c][k] - pos[a][k] for k in range(3)]
        normal = [u[1] * v[2] - u[2] * v[1], u[2] * v[0] - u[0] * v[2], u[0] * v[1] - u[1] * v[0]]
        if normal_len(normal) <= 1e-12:
            continue
        for i in {a, b, c} & zero:
            for k in range(3):
                accum[i][k] += normal[k]
    return {i: tuple(x / normal_len(n) for x in n) for i, n in accum.items() if normal_len(n) > 1e-12}


def inspect_mesh(mesh, bones=None):
    zero = {i for i, v in enumerate(mesh["normals"]) if normal_len(v) <= 1e-8}
    bad = [i for i, v in enumerate(mesh["weights"]) if abs(sum(v) - 1.0) > 1e-3]
    joint_ids = {k for row in mesh["joints"] for k in row}
    bad_joint_ids = sorted(i for i in joint_ids if bones is not None and i >= len(bones["bones"]))
    predicted = normal_replacements(mesh, zero) if zero else {}
    report = {
        k: mesh[k]
        for k in (
            "name",
            "vertex_count",
            "triangle_count",
            "has_skin",
            "snapshot_sha256",
            "snapshot_bytes",
            "index_element_bits",
            "binding_block",
            "colour_element_bytes",
        )
    }
    report.update(
        zero_normal_vertices=sorted(zero),
        unrepairable_normal_vertices=sorted(zero - predicted.keys()),
        non_unit_weight_vertices=bad,
        distinct_joint_count=len(joint_ids),
        influences_histogram=dict(Counter(map(len, mesh["weights"]))),
        missing_bone_indices=bad_joint_ids,
        known_layout="fe126-le-v1",
        all_native_fields_certified=False,
    )
    return report


def repair_bytes(data, mesh):
    """Return exact-length copy plus a list of guarded old/new byte spans."""
    require(
        len(data) == mesh["snapshot_bytes"] and sha256(data).hexdigest() == mesh["snapshot_sha256"],
        "the original mesh SHA-256 changed since inspection",
    )
    # Reparse to ensure that even a caller-supplied map cannot point outside typed native fields.
    require(parse_mesh_bytes(data) == mesh, "mesh/source mapping changed since inspection")
    result, edits = bytearray(data), []

    def put(off, old, replacement, kind, vertex):
        fmt = "<" + "f" * len(old)
        want, new = struct.pack(fmt, *old), struct.pack(fmt, *replacement)
        require(data[off : off + len(want)] == want, "the expected old float bytes changed")
        if want != new:
            result[off : off + len(new)] = new
            edits.append(
                {
                    "vertex": vertex,
                    "field": kind,
                    "offset": off,
                    "old_hex": want.hex(),
                    "new_hex": new.hex(),
                }
            )

    for i, w in enumerate(mesh["weights"]):
        total = sum(w)
        if abs(total - 1) > 1e-3:
            put(mesh["weight_offsets"][i], w, [x / total for x in w], "weights", i)
    zero = {i for i, v in enumerate(mesh["normals"]) if normal_len(v) <= 1e-8}
    for i, n in sorted(normal_replacements(mesh, zero).items()):
        put(mesh["normal_offsets"][i], mesh["normals"][i], n, "normal", i)
    verified = bytes(result)
    require(len(verified) == len(data), "repair changed the byte layout")
    parse_mesh_bytes(verified)
    return verified, edits


def partition(mesh):
    """Partition actual triangles rather than truncate a native bone palette at 70."""
    current, members = [], set()
    ix = mesh["indices"]
    for i in range(0, len(ix), 3):
        tri = ix[i : i + 3]
        used = (
            {j for v in tri for j, w in zip(mesh["joints"][v], mesh["weights"][v]) if w > 0}
            if mesh["has_skin"]
            else set()
        )
        if current and len(used | members) > LIMIT:
            yield current, sorted(members)
            current, members = [], set()
        current.extend(tri)
        members.update(used)
    if current:
        yield current, sorted(members)


class GltfBuffers:
    def __init__(self):
        self.bin = bytearray()
        self.views = []
        self.accessors = []

    def view(self, data, target=None):
        self.bin.extend(b"\0" * (-len(self.bin) % 4))
        entry = {"buffer": 0, "byteOffset": len(self.bin), "byteLength": len(data)}
        if target:
            entry["target"] = target
        self.views.append(entry)
        self.bin.extend(data)
        return len(self.views) - 1

    def accessor(self, rows, width, fmt, component, kind, target=None, bounds=False):
        pack = struct.Struct("<" + fmt * width).pack
        view = self.view(b"".join(pack(*r) for r in rows), target)
        a = {"bufferView": view, "componentType": component, "count": len(rows), "type": kind}
        if bounds:
            a.update(min=[min(col) for col in zip(*rows)], max=[max(col) for col in zip(*rows)])
        self.accessors.append(a)
        return len(self.accessors) - 1


def gltf_primitive(mesh, part, palette, mapping, buffer, derived):
    vmap = {v: i for i, v in enumerate(sorted(set(part)))}
    ordered = list(vmap)
    a = buffer.accessor
    attrs = {"POSITION": a([mesh["positions"][i] for i in ordered], 3, "f", 5126, "VEC3", 34962, True)}
    normals = mesh["normals"]
    zero = {i for i in ordered if normals and normal_len(normals[i]) <= 1e-8}
    if normals and zero <= derived.keys():

        def vertex_normals():
            result = []
            for i in ordered:
                result.append(
                    derived[i] if i in derived else [x / normal_len(normals[i]) for x in normals[i]]
                )
            return result

        vals = vertex_normals()
        attrs["NORMAL"] = a(vals, 3, "f", 5126, "VEC3", 34962)
    if mesh["uvs"]:
        attrs["TEXCOORD_0"] = a([mesh["uvs"][i] for i in ordered], 2, "f", 5126, "VEC2", 34962)
    if mesh["has_skin"]:
        ji, wi = [], []
        for i in ordered:
            w = list(mesh["weights"][i])
            joints = [mapping[k] if factor > 0 else 0 for k, factor in zip(mesh["joints"][i], w)]
            ji.append(joints + [0] * (4 - len(joints)))
            wi.append([x / sum(w) for x in w] + [0.0] * (4 - len(w)))
        attrs["JOINTS_0"] = a(ji, 4, "H", 5123, "VEC4", 34962)
        attrs["WEIGHTS_0"] = a(wi, 4, "f", 5126, "VEC4", 34962)
    wide = len(ordered) > 65536
    index_format, component_type = ("I", 5125) if wide else ("H", 5123)
    indices = a(
        [(vmap[v],) for v in part], 1, index_format, component_type, "SCALAR", 34963
    )
    return {"attributes": attrs, "indices": indices, "extras": {"native_joint_palette": palette}}


def attach_skin(doc, mesh, nodes, roots, buffers):
    ids = sorted({k for row, w in zip(mesh["joints"], mesh["weights"]) for k, v in zip(row, w) if v > 0})
    parsed = mesh.get("bone_tree")
    inverse = mesh.get("verified_inverse_bind_matrices")
    if parsed is not None:
        bones = parsed["bones"]
        require(all(k < len(bones) for k in ids), "skin references a missing parsed bone")
        ids = list(range(len(bones)))  # preserves parents not directly influencing this mesh
    else:
        bones = None
    mapping = {b: i for i, b in enumerate(ids)}
    require(ids and len(ids) <= MAX_JOINTS, "empty or oversized skin")
    for k in ids:
        name = bones[k]["name"] if bones else f"NativeJoint_{k}"
        nodes.append({"name": name, "extras": {"native_index": k}})
    for k in ids:
        p = bones[k]["parent"] if bones else -1
        this = 1 + mapping[k]
        if p == -1:
            roots.append(this)
        else:
            nodes[1 + mapping[p]].setdefault("children", []).append(this)
    skin = {"joints": [1 + mapping[k] for k in ids]}
    if inverse is not None:
        require(
            all(
                k in inverse and len(inverse[k]) == 16 and all(map(math.isfinite, inverse[k]))
                for k in ids
            ),
            "invalid separately verified inverse-bind matrices",
        )
        # An inverse matrix alone does not define the viewer's rest hierarchy.
        local = mesh.get("verified_local_bind_matrices", {})
        require(
            all(k in local and len(local[k]) == 16 and all(map(math.isfinite, local[k])) for k in ids),
            "verified local bind matrices also required for native rest transforms",
        )
        for k in ids:
            nodes[1 + mapping[k]]["matrix"] = local[k]
        skin["inverseBindMatrices"] = buffers.accessor([inverse[k] for k in ids], 16, "f", 5126, "MAT4")
    doc["skins"] = [skin]
    doc["extras"]["inverse_bind_source"] = (
        "verified_matrices" if inverse else "not mapped; identity preview only"
    )
    nodes[0]["skin"] = 0
    return mapping


def export_glb(mesh: dict, png_bytes: Optional[bytes] = None) -> bytes:
    """Make a glTF 2.0 binary. Original byte offsets are never exported as editable engine data."""
    require(mesh.get("_p6_native_layout"), "pass a parsed FE126 mesh or install the legacy adapter")
    buf = GltfBuffers()
    nodes = [{"mesh": 0, "name": mesh["name"]}]
    roots = [0]
    doc = {
        "asset": {"version": "2.0", "generator": "Kritika P6 native skin adapter"},
        "nodes": nodes,
        "scenes": [{"nodes": roots}],
        "scene": 0,
        "extras": {"source_layout": "fe126-le-v1", "raw_matrix_semantics_certified": False},
    }
    mapping = attach_skin(doc, mesh, nodes, roots, buf) if mesh["has_skin"] else {}
    zero = {i for i, n in enumerate(mesh["normals"]) if normal_len(n) <= 1e-8}
    derived = normal_replacements(mesh, zero) if zero else {}
    primitives = [gltf_primitive(mesh, *p, mapping, buf, derived) for p in partition(mesh)]
    doc["meshes"] = [{"primitives": primitives}]
    if png_bytes is not None:
        require(
            png_bytes.startswith(b"\x89PNG\r\n\x1a\n")
            and 33 <= len(png_bytes) <= MAX_BYTES
            and mesh["uvs"],
            "embedding a texture requires a PNG and native UV1",
        )
        doc.update(
            images=[{"mimeType": "image/png", "bufferView": buf.view(png_bytes)}],
            textures=[{"source": 0}],
            materials=[
                {
                    "pbrMetallicRoughness": {
                        "baseColorTexture": {"index": 0},
                        "metallicFactor": 0,
                        "roughnessFactor": 1,
                    }
                }
            ],
        )
        for p in primitives:
            p["material"] = 0
    doc.update(bufferViews=buf.views, accessors=buf.accessors, buffers=[{"byteLength": len(buf.bin)}])
    j = json.dumps(doc, ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode()
    j += b" " * (-len(j) % 4)
    buf.bin.extend(b"\0" * (-len(buf.bin) % 4))
    chunks = (
        struct.pack("<II", len(j), 0x4E4F534A)
        + j
        + struct.pack("<II", len(buf.bin), 0x004E4942)
        + buf.bin
    )
    return struct.pack("<4sII", b"glTF", 2, 12 + len(chunks)) + chunks


def install(parser_module):
    """Opt-in: keep the host's pre-existing fallback for formats other than dynamic FE126."""
    old_parse, old_export = parser_module.parse_mesh_bytes, parser_module.export_glb

    def parse(data: bytes) -> dict:
        if len(data) >= 4 and struct.unpack_from("<I", data)[0] == MAGIC:
            return parse_mesh_bytes(data)
        return old_parse(data)

    def export(mesh: dict, png_bytes: Optional[bytes] = None) -> bytes:
        if mesh.get("_p6_native_layout"):
            return export_glb(mesh, png_bytes)
        return old_export(mesh, png_bytes)

    parser_module.parse_mesh_bytes, parser_module.export_glb = parse, export
