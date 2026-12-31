# 【模块职责】适配已知松散 FE126 网格和骨骼的解析、零法线修整及 GLB 导出。
# 【上游入口与下游输出】独立查看器通过 install 接入 parse_mesh_bytes 等；返回校验后的字节、索引、蒙皮或 GLB。
# 【线程模型与不变量】调用线程同步；未知绑定段不推断，无认证逆绑定矩阵时只提供预览。
# 【安全修改指南（供人类与轻量 AI 阅读）】改流布局或分区先跑 python3 model_viewer_upgrade/test_kritika_skin_addon.py。
"""Standalone KritikaModelViewer adapter for the documented loose FE126 layout.

No protected archive access. Unclassified bind blocks are retained as metadata;
a GLB without independently supplied transforms is explicitly a skin preview.
"""

# Support the package entry and the documented standalone two-file installation.
if __package__:
    from .kritika_skin_mesh import (
        Cursor,
        LIMIT,
        MAGIC,
        MAX_BYTES,
        MAX_JOINTS,
        NativeLayoutError,
        Optional,
        SECTION,
        SKIN,
        colour_block,
        indices,
        inspect_mesh,
        json,
        math,
        normal_len,
        normal_replacements,
        parse_bone_bytes,
        parse_mesh_bytes,
        repair_bytes,
        require,
        skin_stream,
        stream,
        struct,
        validate_matrix4x4,
        validate_size,
    )
else:
    from kritika_skin_mesh import (
        Cursor,
        LIMIT,
        MAGIC,
        MAX_BYTES,
        MAX_JOINTS,
        NativeLayoutError,
        Optional,
        SECTION,
        SKIN,
        colour_block,
        indices,
        inspect_mesh,
        json,
        math,
        normal_len,
        normal_replacements,
        parse_bone_bytes,
        parse_mesh_bytes,
        repair_bytes,
        require,
        skin_stream,
        stream,
        struct,
        validate_matrix4x4,
        validate_size,
    )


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
    wide = len(ordered) >= 65536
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
        require(isinstance(inverse, dict), "invalid separately verified inverse-bind matrices")
        # An inverse matrix alone does not define the viewer's rest hierarchy.
        local = mesh.get("verified_local_bind_matrices", {})
        require(
            isinstance(local, dict),
            "verified local bind matrices also required for native rest transforms",
        )
        validated_inverse = []
        for k in ids:
            require(k in inverse, "invalid separately verified inverse-bind matrices")
            validated_inverse.append(validate_matrix4x4(inverse[k], f"inverse-bind matrix {k}"))
            require(
                k in local,
                "verified local bind matrices also required for native rest transforms",
            )
            nodes[1 + mapping[k]]["matrix"] = list(
                validate_matrix4x4(local[k], f"local-bind matrix {k}")
            )
        skin["inverseBindMatrices"] = buffers.accessor(validated_inverse, 16, "f", 5126, "MAT4")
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
