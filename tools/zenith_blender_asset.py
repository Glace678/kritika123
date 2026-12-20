"""【模块职责】以真实 Blender 4.3.2 把私有曲率网格打成能编辑并重新导入的分簇资产。
【上游入口与下游输出】现有 refined-private.npz、明确一方绑定／可选 PNG；新建 .blend 和 GLB。
【线程模型与不变量】只处理单进程私有素材，不丢索引、四权重、UV 或独立分簇；不执行输入。
【安全修改指南】缺原版绑定不得猜测；已验证的平层一方骨架不代表库存角色或 D3D9 实机。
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


def gltf_json(path):
    raw = data_file(path)
    identifier, version, length, size, kind = struct.unpack_from("<4sIII4s", raw)
    require(identifier == b"glTF" and version == 2 and length == len(raw) and kind == b"JSON",
            "bad exported GLB frame")
    require(0 < size <= len(raw) - 20, "bad GLB JSON block")
    return json.loads(raw[20:20 + size])


def inspect_glb(path, expected_faces, skinned, textured, normal_mapped):
    document = gltf_json(path)
    accessors = document["accessors"]
    faces = 0
    palettes = [len(row["joints"]) for row in document.get("skins", [])]
    require(all(1 <= length <= MAX_BONES for length in palettes), "GLB palette overflow")
    images = document.get("images", [])
    require(bool(palettes) == skinned and bool(images) == textured, "exported attributes missing")
    require(all("bufferView" in image and "uri" not in image for image in images), "texture not embedded")
    for mesh in document["meshes"]:
        for part in mesh["primitives"]:
            index = accessors[part["indices"]]
            attributes = part["attributes"]
            require({"POSITION", "NORMAL", "TEXCOORD_0"} <= attributes.keys(), "lost surface attributes")
            if skinned:
                require({"JOINTS_0", "WEIGHTS_0"} <= attributes.keys(), "lost glTF skin weights")
            if normal_mapped:
                material = document["materials"][part["material"]]
                texture = document["textures"][material["normalTexture"]["index"]]
                require("bufferView" in images[texture["source"]], "normal map is not embedded")
            points = accessors[attributes["POSITION"]]["count"]
            require(points <= MAX_VERTICES and index["componentType"] in (5121, 5123), "GLB index overflow")
            require(index["count"] % 3 == 0 and part.get("mode", 4) == 4, "lost triangle indices")
            faces += index["count"] // 3
    require(faces == expected_faces, "GLB exported a different triangle count")
    return dict(triangles=faces, palettes=palettes, embeddedImageCount=len(document.get("images", [])))


def inspect_reimport(path, reference, faces, normal_proof=None, texture_uv=None, slot_proof=None):
    bpy.ops.wm.read_factory_settings(use_empty=True)
    status = bpy.ops.import_scene.gltf(filepath=str(path), disable_bone_shape=True)
    require("FINISHED" in status, "Blender cannot reopen exported GLB")
    bpy.context.view_layer.update()
    output = [obj for obj in bpy.context.scene.objects if obj.type == "MESH"]
    require(len(output) == len(reference), "different imported mesh count")
    count = 0
    for obj in output:
        source = reference.get(obj.name)
        require(source is not None, "different local mesh identity")
        require(signatures_match(obj, source), "GLB reimport changed source skin or vertex")
        if texture_uv is not None:
            require(texture_binding_matches(texture_binding(obj), texture_uv[obj.name]),
                    "GLB reimport changed texture UV bindings")
        if normal_proof is not None:
            uv, expected_pixels = normal_proof
            require(uv_signature(obj) == uv[obj.name], "GLB reimport changed normal UV bindings")
            imported_pixels = rgb(normal_image(obj.active_material))
            require(imported_pixels.shape == expected_pixels.shape, "normal map pixel count changed")
            require(np.max(abs(imported_pixels - expected_pixels)) <= 1 / 255 + 1.e-6,
                    "normal map signal changed")
        if slot_proof is not None:
            require(slot_faces(obj) == slot_proof[obj.name], "GLB reimport changed authored face slots")
        count += len(obj.data.polygons)
    require(count == faces, "GLB reopened a different triangle count")
    return count


def signatures_match(obj, source):
    points = signatures(obj)
    if points.keys() != source.keys() or not obj.data.uv_layers:
        return False
    for coordinate, variants in source.items():
        for expected in variants:
            if not any(weights_close(actual, expected) for actual in points[coordinate]):
                return False
    for coordinate, variants in points.items():
        for actual in variants:
            if not any(weights_close(actual, expected) for expected in source[coordinate]):
                return False
    return True


def bake_parts(source):
    faces, weights, bones = (source[key] for key in ("indices", "skinWeights", "boneIds"))
    require(not len(bones) and len(faces) <= 16384, "normal bake requires a small static authored mesh")
    parts = list(batches(faces, weights, bones))
    require(len(parts) == 1, "normal bake requires one static partition per asset")
    return parts[0]


def prepare_bake(opts, low, low_parts):
    high_path = getattr(opts, "bake_normal_from", None)
    if high_path is None:
        require(getattr(opts, "bake_normal_sha256", None) is None and getattr(opts, "bake_size", None) is None
                and getattr(opts, "bake_cage", None) is None, "provide the authored source for bake options")
        return None
    require(opts.normal is None and opts.normal_sha256 is None, "choose either --normal or --bake-normal-from")
    require(opts.bake_normal_sha256 is not None, "high mesh digest required")
    require(opts.bake_size in (16, 32, 64, 128, 256), "use an explicit supported bake size")
    require(opts.bake_cage is not None and 0 < opts.bake_cage <= 1, "use an explicit cage up to 1 author unit")
    require(not len(low["boneIds"]) and len(low_parts) == 1 and len(low["indices"]) <= 16384,
            "normal bake requires a small static one-partition target")
    uv = low["uv"][low["indices"]]
    delta = uv[:, 1:] - uv[:, :1]
    area = delta[:, 0, 0] * delta[:, 1, 1] - delta[:, 0, 1] * delta[:, 1, 0]
    require(np.all(abs(area) > 1.e-10), "target bake UV contains a degenerate triangle")
    high = mesh_payload(data_file(high_path, opts.bake_normal_sha256))
    return high, bake_parts(high)


def cpu_normal_bake(opts, source, low, bake, output):
    high, high_part = bake
    high_obj = object_mesh("Owned high bake source", high, high_part, bpy.data.materials.new("High surface"))
    mat = bpy.data.materials.new("Low bake target")
    mat.use_nodes = True
    low_obj = object_mesh("Owned low bake target", source, low, mat)
    size = opts.bake_size
    image = bpy.data.images.new("Author tangent normal bake", size, size, alpha=False)
    image.colorspace_settings.name = "Non-Color"
    node = mat.node_tree.nodes.new("ShaderNodeTexImage")
    node.image = image
    mat.node_tree.nodes.active = node
    scene = bpy.context.scene
    scene.render.engine = "CYCLES"
    scene.cycles.device = "CPU"
    scene.cycles.samples = 1
    scene.render.threads_mode = "FIXED"
    scene.render.threads = 2
    high_obj.select_set(True)
    low_obj.select_set(True)
    bpy.context.view_layer.objects.active = low_obj
    result = bpy.ops.object.bake(type="NORMAL", normal_space="TANGENT", use_selected_to_active=True,
                                 cage_extrusion=opts.bake_cage, margin=0)
    require("FINISHED" in result, "Cycles selected-to-active normal bake failed")
    path = output / "baked-normal.png"
    image.filepath_raw = str(path)
    image.file_format = "PNG"
    image.save()
    digest = sha256(data_file(path)).hexdigest()
    report = dict(engine="cycles-cpu", method="selected-to-active-tangent", width=size, height=size,
                  highMeshSha256=opts.bake_normal_sha256, pngSha256=digest, cage=opts.bake_cage)
    bpy.ops.wm.read_factory_settings(use_empty=True)
    return SimpleNamespace(**(vars(opts) | dict(normal=path, normal_sha256=digest))), report


def export(opts, source=None):
    require(bpy.app.background and bpy.app.version == (4, 3, 2), "requires headless Blender 4.3.2")
    if source is None:
        source = mesh_payload(data_file(opts.mesh, opts.mesh_sha256))
    faces, weights, bones = (source[key] for key in ("indices", "skinWeights", "boneIds"))
    preserve_volume = opts.preserve_volume
    require(not preserve_volume or len(bones) > 0, "volume preservation requires a bound mesh")
    rest = rest_payload(opts, bones)
    packed = list(batches(faces, weights, bones))
    proof = audit(packed, faces, weights, bones)
    bake = prepare_bake(opts, source, packed)
    output = opts.output.resolve()
    output.mkdir()
    bpy.ops.wm.read_factory_settings(use_empty=True)
    bake_report = None
    if bake is not None:
        opts, bake_report = cpu_normal_bake(opts, source, packed[0], bake, output)
    mat = material(opts)
    models = {}
    normal_uv = {}
    texture_uv = {}
    slot_proof = {}
    for index, part in enumerate(packed):
        model = object_mesh(f"zenith_part_{index:03}", source, part, mat)
        bind_object(model, part, rest, preserve_volume)
        models[model.name] = signatures(model)
        if "materialIds" in source:
            slot_proof[model.name] = slot_faces(model)
        if lod_mode(opts):
            texture_uv[model.name] = texture_binding(model)
        if opts.normal is not None:
            normal_uv[model.name] = uv_signature(model)
    blend, exchange = output / "asset.blend", output / "asset.glb"
    require("FINISHED" in bpy.ops.wm.save_as_mainfile(filepath=str(blend)), "Blender save failed")
    gltf = bpy.ops.export_scene.gltf(filepath=str(exchange), export_format="GLB", export_animations=False)
    require("FINISHED" in gltf, "Blender glTF export failed")
    mapped = opts.normal is not None
    wire = inspect_glb(exchange, len(faces), bool(len(bones)), mapped or opts.texture is not None, mapped)
    proof_inputs = (normal_uv, rgb(normal_image(mat))) if mapped else None
    imported = inspect_reimport(
        exchange, models, len(faces), proof_inputs, texture_uv or None, slot_proof or None)
    if getattr(opts, "rigged_lod", False):
        verify_saved_rig(blend, models, texture_uv, rest, preserve_volume)
    if mapped:
        wire["verifiedNormalSha256"] = opts.normal_sha256
    receipt = dict(scope="owned geometry with explicit flat bind; not native D3D9",
                version=bpy.app.version_string, sourceSha256=opts.mesh_sha256, partition=proof,
                blendSkinning="preserve_volume" if preserve_volume else "linear",
                glbSkinning="standard glTF skin; Blender modifier is not exported",
                glb=wire, importedTriangles=imported, glbSha256=sha256(data_file(exchange)).hexdigest(),
                blendSha256=sha256(data_file(blend)).hexdigest())
    if bake_report is not None:
        receipt["bakedNormal"] = bake_report
    return receipt


def verify_saved_rig(blend, models, uv, rest, preserve_volume):
    opened = bpy.ops.wm.open_mainfile(filepath=str(blend), load_ui=False)
    require("FINISHED" in opened, "Blender could not reopen its own LOD")
    for name, source in models.items():
        obj = bpy.data.objects[name]
        require(signatures_match(obj, source) and texture_binding(obj) == uv[name],
                "Saved Blender LOD changed vertex, skin or UV")
        modifier = next(item for item in obj.modifiers if item.type == "ARMATURE")
        require(modifier.use_deform_preserve_volume == preserve_volume, "Saved Blender LOD changed skin mode")
        bones = modifier.object.data.bones
        for group in obj.vertex_groups:
            bone = bones[group.name]
            identity = int(group.name.removeprefix("AuthorJoint_"))
            head, tail = rest[identity]
            require(np.allclose(bone.head_local, head, atol=1.e-6, rtol=0)
                    and np.allclose(bone.tail_local, tail, atol=1.e-6, rtol=0), "Saved Blender bind moved")


def lod_mode(opts):
    return getattr(opts, "static_lod", False) or getattr(opts, "rigged_lod", False)


def lod_levels(source, rigged, preserve_slots=False):
    from zenith.mesh.qem8 import QEM8

    require(bool(len(source["boneIds"])) == rigged, "LOD mode does not match declared rig")
    from zenith.mesh.qem_rigid_weights import ConstantSkinQEM
    mesh = tuple(source[key] for key in ("positions", "indices", "uv", "skinWeights"))
    faces = mesh[1]
    require(24 <= len(faces) <= 1500, "Static LOD expects 24..1500 triangles")
    list(batches(faces, mesh[3], source["boneIds"]))
    materials = source.get("materialIds")
    if materials is not None:
        require(materials.shape == (len(faces),) and materials.dtype.kind in "iu"
                and 0 <= materials.min() <= materials.max() <= 65535, "Invalid author face slot IDs")
    if preserve_slots:
        require(materials is not None and len(np.unique(materials)) == 2,
                "Author dye needs two explicit face slots")
    else:
        require(materials is None or len(np.unique(materials)) == 1, "Enable explicit LOD slot preservation")
    simplify = ConstantSkinQEM if rigged else QEM8
    simplifier = simplify(mesh, source["normals"], materials)
    previous = len(faces) + 1
    for ratio in (1., .55, .28, .12):
        lod, normals, proof = simplifier.reduce(round(len(faces) * ratio))
        points, triangles, uv, weights = lod
        require(proof["targetReached"] and proof["exactPinnedPositions"] and len(triangles) < previous,
                f"Protected topology did not reach distinct {ratio:g} budget: {len(triangles)} triangles")
        previous = len(triangles)
        payload = dict(positions=points, indices=triangles, uv=uv, normals=normals,
                       skinWeights=weights, boneIds=source["boneIds"])
        if preserve_slots:
            surviving = simplifier.lod_materials
            require(np.array_equal(np.unique(surviving), np.unique(materials)), "An author slot vanished")
            payload["materialIds"] = surviving.copy()
        yield ratio, payload, proof


def export_lods(opts):
    require(opts.texture is not None and opts.texture_sha256 is not None, "Static LOD requires a pinned texture")
    require(opts.normal is None and opts.normal_sha256 is None and opts.bake_normal_from is None
            and opts.bake_normal_sha256 is None and opts.bake_size is None and opts.bake_cage is None,
            "LOD does not accept normal-map transfer")
    source = mesh_payload(data_file(opts.mesh, opts.mesh_sha256), read_materials=True)
    output = opts.output.resolve()
    require(not output.exists(), "Choose a fresh output directory")
    rest_payload(opts, source["boneIds"])
    require(opts.rigged_lod or not opts.preserve_volume, "Static LOD does not accept volume preservation")
    texture = None
    if opts.workshop_lod_texture:
        from zenith.mesh.lod_preview import texture_shape

        texture = data_file(opts.texture, opts.texture_sha256)
        texture_shape(texture)
    transforms, times = None, None
    if opts.workshop_lod_pose is not None:
        from zenith.mesh.lod_pose import authored_transforms

        raw_pose = data_file(opts.workshop_lod_pose, opts.workshop_lod_pose_sha256)
        require(len(raw_pose) <= 64 * 1024, "Author pose descriptor too large")
        transforms, times = authored_transforms(
            raw_pose, opts.mesh_sha256, opts.bind_sha256, source["boneIds"].tolist())
    levels = list(lod_levels(source, opts.rigged_lod, opts.workshop_lod_slots))
    require(not opts.workshop_lod_slots or times is not None, "Author LOD dye requires an explicit author clock")
    output.mkdir(mode=0o700)
    rows = []
    for index, (ratio, payload, proof) in enumerate(levels):
        name = f"lod{index}"
        report = export(SimpleNamespace(**{**vars(opts), "output": output / name}), payload)
        report.update(targetRatio=ratio, targetTriangles=proof["targetTriangles"],
                      pinnedEdges=proof["lockedEdges"], uvRoundTrip=True)
        write_receipt(output / name / "asset-receipt.json", report)
        rows.append(dict(id=name, triangles=report["importedTriangles"], targetRatio=ratio,
                         blendSha256=report["blendSha256"], glbSha256=report["glbSha256"]))
    lod_receipt = dict(complete=True, meshSha256=opts.mesh_sha256, textureSha256=opts.texture_sha256,
                       bindSha256=opts.bind_sha256, levels=rows)
    from zenith.mesh.lod_preview import create

    frames = None
    if transforms is not None:
        from zenith.mesh.lod_pose import bake_poses

        frames = bake_poses(levels, transforms)
        lod_receipt["poseSha256"] = opts.workshop_lod_pose_sha256
    create(output / "workshop-lod.zip", lod_receipt, levels, opts.rigged_lod, texture, frames, times)
    write_receipt(output / "lod-receipt.json", lod_receipt)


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


def write_receipt(path, report):
    with path.open("x", encoding="utf-8") as receipt:
        json.dump(report, receipt, allow_nan=False)
        receipt.write("\n")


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
