"""Owned Blender mesh, input limits, material slots, skinning and comparison keys.

Uses the original documented private arrays. No source conversion rules are changed.
"""

from argparse import ArgumentParser
from collections import defaultdict
from hashlib import sha256
from io import BytesIO
import json
import re
from pathlib import Path
import struct
import sys
from types import SimpleNamespace
import zipfile

import bpy
import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "tools"), str(ROOT / "model_viewer_upgrade")]
from zenith.mesh.partition import audit, batches, MAX_BONES, MAX_VERTICES


LIMIT = 16 * 1024 ** 2
NPZ_LIMIT = 64 * 1024 ** 2


def require(ok, comment):
    if not ok:
        raise ValueError(comment)


def data_file(path, digest=None):
    require(path.is_file() and not path.is_symlink(), "explicit local regular file required")
    with path.open("rb") as source:
        raw = source.read(LIMIT + 1)
    require(0 < len(raw) <= LIMIT, "local asset size exceeds bound")
    if digest is not None:
        require(sha256(raw).hexdigest() == digest, "local asset digest differs")
    return raw


def arrays(raw, fields, optional=()):
    with zipfile.ZipFile(BytesIO(raw)) as container:
        items = container.infolist()
        names = {item.filename for item in items}
        require(len(items) == len(names) <= 16 and sum(item.file_size for item in items) <= NPZ_LIMIT,
                "unexpected mesh array bundle")
        require(all("/" not in name and name.endswith(".npy") for name in names), "unexpected archive path")
    with np.load(BytesIO(raw), allow_pickle=False) as bundle:
        return {name: bundle[name] for name in (*fields, *optional) if name in fields or name in bundle}


def mesh_payload(raw, read_materials=False):
    fields = ("positions", "indices", "normals", "uv", "skinWeights", "boneIds")
    optional = ()
    if read_materials:
        optional = ("materialIds",)
    data = arrays(raw, fields, optional)
    vertices, normals, uv = (data[key] for key in ("positions", "normals", "uv"))
    count = len(vertices)
    require(vertices.shape == normals.shape == (count, 3) and uv.shape == (count, 2)
            and 3 <= count <= 140_000, "mesh attribute sizes differ")
    require(all(np.isfinite(rows).all() for rows in (vertices, normals, uv)), "nonfinite mesh attribute")
    require(float(np.max(abs(vertices))) <= 100_000 and float(np.max(abs(uv))) <= 1.0,
            "asset pose or unit-square texture out of scope")
    require(float(np.min(uv)) >= 0, "negative UV unsupported")
    require(np.allclose(np.linalg.norm(normals, axis=1), 1., atol=1.e-5, rtol=0.), "expected unit normals")
    faces = data["indices"]
    require(len(data["skinWeights"]) == count and 1 <= len(faces) <= 280_000, "indices or weights out of scope")
    return data


def rest_payload(opts, bones):
    if not len(bones):
        require(opts.bind is None and opts.bind_sha256 is None, "unexpected static rig")
        return {}
    require(opts.bind is not None and opts.bind_sha256 is not None, "missing genuine independent-joint bind")
    raw = arrays(data_file(opts.bind, opts.bind_sha256), ("boneIds", "heads", "tails"))
    require(np.array_equal(raw["boneIds"], bones), "rest identities differ from mesh")
    head, tail = raw["heads"], raw["tails"]
    require(head.shape == tail.shape == (len(bones), 3), "rest transform shape")
    require(all(np.isfinite(values).all() and float(np.max(abs(values))) <= 100_000 for values in (head, tail)),
            "nonfinite rest or out of scope")
    require(np.all(np.linalg.norm(tail - head, axis=1) > .001), "zero-length bone")
    return {int(bone): (axis(left), axis(right)) for bone, left, right in zip(bones, head, tail, strict=True)}


def axis(value):
    x, y, z = map(float, value)
    return x, -z, y


def joint(identity):
    return f"AuthorJoint_{identity}"


def packed_png(path, digest, non_color=False):
    require(digest is not None, "texture digest is required")
    texture = data_file(path, digest)
    require(len(texture) > 24 and texture[:8] == b"\x89PNG\r\n\x1a\n", "only explicit PNG supported")
    width, height = struct.unpack_from(">II", texture, 16)
    require(0 < width <= 2048 and 0 < height <= 2048, "texture exceeds local bound")
    image = bpy.data.images.load(str(path), check_existing=False)
    require(tuple(image.size) == (width, height), "decoded PNG shape mismatch")
    if non_color:
        image.colorspace_settings.name = "Non-Color"
    image.pack()
    require(data_file(path, digest) == texture, "texture changed during import")
    return image


def texture_node(mat, path, digest, non_color=False):
    mat.use_nodes = True
    node = mat.node_tree.nodes.new("ShaderNodeTexImage")
    node.image = packed_png(path, digest, non_color)
    return node


def material(opts):
    mat = bpy.data.materials.new("Owned authored surface")
    mat.diffuse_color = (.20, .53, .62, 1)
    if opts.texture is not None:
        node = texture_node(mat, opts.texture, opts.texture_sha256)
        shader = mat.node_tree.nodes.get("Principled BSDF")
        mat.node_tree.links.new(node.outputs["Color"], shader.inputs["Base Color"])
    else:
        require(opts.texture_sha256 is None, "missing texture")
    if opts.normal is not None:
        node = texture_node(mat, opts.normal, opts.normal_sha256, non_color=True)
        normal = mat.node_tree.nodes.new("ShaderNodeNormalMap")
        normal.space = "TANGENT"
        shader = mat.node_tree.nodes.get("Principled BSDF")
        mat.node_tree.links.new(node.outputs["Color"], normal.inputs["Color"])
        mat.node_tree.links.new(normal.outputs["Normal"], shader.inputs["Normal"])
    else:
        require(opts.normal_sha256 is None, "missing normal texture")
    return mat


def normal_image(mat):
    shader = next(node for node in mat.node_tree.nodes if node.type == "BSDF_PRINCIPLED")
    normal = shader.inputs["Normal"].links[0].from_node
    require(normal.type == "NORMAL_MAP" and normal.space == "TANGENT", "lost tangent normal node")
    image = normal.inputs["Color"].links[0].from_node.image
    require(image.colorspace_settings.name == "Non-Color", "normal pixels are not linear data")
    return image


def rgb(image):
    pixels = np.empty(len(image.pixels), dtype=np.float32)
    image.pixels.foreach_get(pixels)
    return pixels.reshape(-1, 4)[:, :3]


def uv_signature(obj):
    layer = obj.data.uv_layers.active
    require(layer is not None, "missing active UV")
    points = set()
    for loop in obj.data.loops:
        vertex = obj.data.vertices[loop.vertex_index]
        xyz = point_key(obj.matrix_world @ vertex.co)
        uv = tuple(round(float(value), 5) for value in layer.uv[loop.index].vector)
        points.add((xyz, uv))
    return points


def texture_binding(obj):
    points = defaultdict(set)
    layer = obj.data.uv_layers.active
    require(layer is not None, "missing active texture UV")
    for loop in obj.data.loops:
        vertex = obj.data.vertices[loop.vertex_index]
        xyz = point_key(obj.matrix_world @ vertex.co)
        u, v = layer.uv[loop.index].vector
        points[xyz].add((u, v))
    return {point: sorted(variants) for point, variants in points.items()}


def texture_binding_matches(actual, expected):
    if actual.keys() != expected.keys():
        return False
    for point, source in expected.items():
        if len(actual[point]) != len(source):
            return False
        for (new_u, new_v), (old_u, old_v) in zip(actual[point], source, strict=True):
            # glTF flips V twice through unit-range float32; U is unchanged.
            if new_u != old_u or abs(new_v - old_v) > 2.0 ** -24:
                return False
    return True


def object_mesh(name, source, batch, mat):
    mesh = bpy.data.meshes.new(name)
    points = [axis(source["positions"][i]) for i in batch.vertices]
    normals = [axis(source["normals"][i]) for i in batch.vertices]
    mesh.from_pydata(points, [], batch.triangles.tolist())
    require(not mesh.validate(), "Blender changed input topology")
    mesh.update()
    require(all(face.area > 0 for face in mesh.polygons), "degenerate surface")
    layer = mesh.uv_layers.new(name="UV")
    for loop in mesh.loops:
        u, v = source["uv"][batch.vertices[loop.vertex_index]]
        layer.data[loop.index].uv = (u, 1. - v)
    for face in mesh.polygons:
        face.use_smooth = True
    mesh.normals_split_custom_set_from_vertices(normals)
    obj = bpy.data.objects.new(name, mesh)
    bpy.context.collection.objects.link(obj)
    obj.data.materials.append(mat)
    if "materialIds" in source:
        bind_face_slots(obj, source["materialIds"], batch, mat)
    return obj


def bind_face_slots(obj, ids, batch, base_material):
    ordered = np.unique(ids).tolist()
    base_material.name = f"AuthorSlot_{ordered[0]}"
    alternate = bpy.data.materials.get(f"AuthorSlot_{ordered[1]}")
    if alternate is None:
        alternate = base_material.copy()
        alternate.name = f"AuthorSlot_{ordered[1]}"
    obj.data.materials.append(alternate)
    for face in obj.data.polygons:
        value = int(ids[batch.first + face.index])
        face.material_index = ordered.index(value)


def slot_faces(obj):
    rows = {}
    for face in obj.data.polygons:
        material = obj.data.materials[face.material_index].name
        points = tuple(sorted(point_key(obj.matrix_world @ obj.data.vertices[i].co) for i in face.vertices))
        require(points not in rows, "Ambiguous author triangle slot")
        rows[points] = material
    return rows


def bind_object(obj, batch, rest, preserve_volume=False):
    if not len(batch.palette):
        return
    rig = bpy.data.armatures.new(obj.name + "_rig")
    carrier = bpy.data.objects.new(obj.name + "_rig", rig)
    bpy.context.collection.objects.link(carrier)
    bpy.context.view_layer.objects.active = carrier
    bpy.ops.object.mode_set(mode="EDIT")
    for identity in batch.palette:
        bone = rig.edit_bones.new(joint(identity))
        bone.head, bone.tail = rest[int(identity)]
    bpy.ops.object.mode_set(mode="OBJECT")
    obj.parent = carrier
    modifier = obj.modifiers.new("Verified owned bind", "ARMATURE")
    modifier.object = carrier
    modifier.use_deform_preserve_volume = preserve_volume
    groups = [obj.vertex_groups.new(name=joint(identity)) for identity in batch.palette]
    for index, (slots, weights) in enumerate(zip(batch.slots, batch.weights, strict=True)):
        for slot, weight in zip(slots, weights, strict=True):
            if weight:
                groups[slot].add([index], float(weight), "REPLACE")


def point_key(coordinate):
    return tuple(round(float(value), 6) for value in coordinate)


def weight_key(vertex, groups):
    values = [(groups[link.group].name, float(link.weight)) for link in vertex.groups if link.weight > 0]
    return tuple(sorted(values))


def signatures(obj):
    result = defaultdict(set)
    for vertex in obj.data.vertices:
        result[point_key(obj.matrix_world @ vertex.co)].add(weight_key(vertex, obj.vertex_groups))
    return result


def weights_close(actual, expected):
    if len(actual) != len(expected):
        return False
    for (first, value), (second, want) in zip(actual, expected, strict=True):
        if first != second or abs(value - want) > 1.e-6:
            return False
    return True


def write_receipt(path, report):
    with path.open("x", encoding="utf-8") as receipt:
        json.dump(report, receipt, allow_nan=False)
        receipt.write("\n")
