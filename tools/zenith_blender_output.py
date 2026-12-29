"""Inspect, bake and export authored Blender meshes and LODs.

The normal asset tool owns command parsing; this module never starts a job at import.
"""

from types import SimpleNamespace

from zenith_blender_mesh import (
    bind_object,
    bpy,
    data_file,
    json,
    material,
    mesh_payload,
    normal_image,
    np,
    object_mesh,
    require,
    rest_payload,
    rgb,
    sha256,
    signatures,
    slot_faces,
    struct,
    texture_binding,
    texture_binding_matches,
    uv_signature,
    weights_close,
    write_receipt,
)
from zenith.mesh.partition import MAX_BONES, MAX_VERTICES, audit, batches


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
