"""【模块职责】将自有交换网格写为可独立读取的 glTF 2.0 二进制文件。
【上游入口与下游输出】骨架/动画硬件工作台传入已审计的值；输出 GLB 标头、JSON 与对齐的 BIN。
【线程模型与不变量】min/max 是实际存储值，索引、关节、UV 与动画顺序不变；不覆盖已完成文件。
【安全修改指南】改标量编码后，用独立解包器比较实际范围、二进制块与文件边界。
"""
import json
import math
import struct

from common.new_output import new_output_path
from p6_skeleton_values import require, skeleton, unit, vec


def normalized_rows(rows):
    for row in rows:
        total = sum(row)
        yield tuple(value / total for value in row)


def pack_mesh_primitives(doc, binary):
    primitives = []
    for p in doc["primitives"]:
        palette = p["palette"]
        joints = (tuple(palette[index] for index in row) for row in p["joints"])
        attrs = {
            "POSITION": binary(p["positions"], 3, "f", 5126, "VEC3", True, 34962),
            "NORMAL": binary((unit(q) for q in p["normals"]), 3, "f", 5126, "VEC3", target=34962),
            "WEIGHTS_0": binary(normalized_rows(p["weights"]), 4, "f", 5126, "VEC4", target=34962),
            "JOINTS_0": binary(joints, 4, "H", 5123, "VEC4", target=34962),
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
                "indices": binary(((index,) for index in p["indices"]), 1, "I", 5125, "SCALAR", target=34963),
            }
        )
    return primitives


def stored_key_times(times):
    """glTF samplers must increase in the written FLOAT stream, not just in the source doubles."""
    previous = -1.0
    scalar = struct.Struct("<f")
    for index, value in enumerate(times):
        try:
            rounded = scalar.unpack(scalar.pack(value))[0]
        except (OverflowError, struct.error) as error:
            raise ValueError(f"animation key time {index} is outside FLOAT range") from error
        require(math.isfinite(rounded) and rounded >= 0, f"invalid animation key time {index}")
        require(rounded > previous, f"animation key times not strictly increasing as FLOAT at {index}")
        yield (rounded,)
        previous = rounded


def pack_animation_channels(doc, binary):
    anims = []
    for a in doc.get("animations", []):
        channels = []
        samplers = []
        for t in a["tracks"]:
            inp = binary(stored_key_times(t["times"]), 1, "f", 5126, "SCALAR", True)
            k = 4 if t["path"] == "rotation" else 3
            out = binary(t["values"], k, "f", 5126, "VEC" + str(k))
            channels.append({"sampler": len(samplers), "target": {"node": t["bone"], "path": t["path"]}})
            samplers.append({"input": inp, "output": out, "interpolation": "LINEAR"})
        if channels:
            anims.append({"name": a.get("name", ""), "samplers": samplers, "channels": channels})
    return anims


def write_glb_container(path, data, buf):
    encoded = json.dumps(data, separators=(",", ":"), ensure_ascii=False, allow_nan=False).encode()
    encoded += b" " * (-len(encoded) % 4)
    buf.extend(bytes(-len(buf) % 4))
    require(not path.exists(), "refuse to overwrite an existing GLB")
    header = struct.pack("<4sIIII", b"glTF", 2, 28 + len(encoded) + len(buf), len(encoded), 0x4E4F534A)
    binary_header = struct.pack("<II", len(buf), 0x004E4942)
    with new_output_path(path, ".glb-output-", "asset.glb") as staged:
        with staged.open("xb") as stream:
            for part in (header, encoded, binary_header, buf):
                stream.write(part)


class GlbBuffer:
    """A single aligned binary buffer; declared limits describe its emitted component values."""

    def __init__(self):
        self.data = bytearray()
        self.views = []
        self.accessors = []

    def add(self, rows, width, fmt, component, shape, limits=False, target=None):
        self.data.extend(bytes(-len(self.data) % 4))
        start = len(self.data)
        packed = struct.Struct("<" + fmt * width)
        bounds = {}
        if limits:
            bounds = self.append_with_bounds(iter(rows), packed)
        else:
            for row in rows:
                self.data.extend(packed.pack(*row))
        view = {"buffer": 0, "byteOffset": start, "byteLength": len(self.data) - start}
        if target:
            view["target"] = target
        accessor = {"bufferView": len(self.views), "componentType": component,
                    "count": view["byteLength"] // packed.size, "type": shape, **bounds}
        self.views.append(view)
        self.accessors.append(accessor)
        return len(self.accessors) - 1

    def append_with_bounds(self, rows, packed):
        first = next(rows)
        self.data.extend(packed.pack(*first))
        smallest, largest = list(first), list(first)
        for row in rows:
            self.data.extend(packed.pack(*row))
            for index, value in enumerate(row):
                smallest[index] = min(smallest[index], value)
                largest[index] = max(largest[index], value)
        # Round both limits to the exact stored scalar type.
        return {"min": list(packed.unpack(packed.pack(*smallest))),
                "max": list(packed.unpack(packed.pack(*largest)))}


def write_glb(doc, path):
    """glTF 2.0: per-mesh local palette indices expand into a shared skin; data is 4-byte aligned."""
    nodes = []
    roots, children, _ = skeleton(doc)
    storage = GlbBuffer()
    binary = storage.add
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
    ibm = binary((bone["inverseBindMatrix"] for bone in doc["bones"]), 16, "f", 5126, "MAT4")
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
        "accessors": storage.accessors,
        "bufferViews": storage.views,
        "buffers": [{"byteLength": len(storage.data)}],
    }
    if anims:
        data["animations"] = anims
    write_glb_container(path, data, storage.data)
