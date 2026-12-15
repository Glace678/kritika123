# 【模块职责】从已提供的原件包只读提取有散列证明的骨架和动作姿态，供物理约束与轨迹测量。
# 【上游入口与下游输出】复用既有 p9_native_clip 解析；只返回父链、位姿和可审计数字，不写出资产。
# 【线程模型与不变量】同一时刻只读一条动作。校验文件名、长度、摘要、结构往返、父链与动作重映射。
# 【安全修改指南（供人类与轻量 AI 阅读）】只允许明确选择的本地原件包，不能把手部轨迹当作原版装备轨迹。
import hashlib
import json
from pathlib import PurePosixPath
from zipfile import ZipFile

from zenith_physics import integer


def verified(pack, folder, entry):
    file = entry["filename"]
    if PurePosixPath(file).name != file or "/" in file or "\\" in file:
        raise ValueError("asset must be a plain basename")
    source = pack.getinfo(folder + "/" + file)
    if source.file_size != entry["size"] or source.file_size > 32 << 20:
        raise ValueError("rig metadata size differs")
    payload = pack.read(source)
    if hashlib.sha256(payload).hexdigest() != entry["sha256"]:
        raise ValueError("rig source digest mismatch")
    return payload


def load_rig(path, selected):
    from p9_native_clip import animation, pose, skeleton

    prefix = "03_real_native_character_rigs/"
    with ZipFile(path) as pack:
        suffix = "_owner_rig_descriptor.json"
        items = sorted(s for s in pack.namelist() if s.startswith(prefix) and s.endswith(suffix))
        if len(items) != 2 or len(set(items)) != len(items):
            raise ValueError("expected two distinct owner-supplied rig descriptors")
        entry = items[integer(selected, 0, 1)]
        folder = entry.rsplit("/", 1)[0]
        if pack.getinfo(entry).file_size > 8 << 20:
            raise ValueError("oversized rig descriptor")
        manifest = pack.read(entry)
        doc = json.loads(manifest)
        if folder != prefix + doc["character"]:
            raise ValueError("mismatched asset owner")
        info = doc["source_files"]
        clip = verified(pack, folder, info["anim"])
        data = verified(pack, folder, info["bone"])
    bones, parents, _, checks = skeleton(data, doc["skeleton"], clip)
    ref = doc["animation"]["parsed_anim"]
    arrays, _, _ = animation(clip, ref, bones)
    world = pose(parents, *arrays)
    labels = [joint["name"] for joint in bones]
    checks.update(
        descriptor_sha256=hashlib.sha256(manifest).hexdigest(), index=selected, frame_count=len(world),
        source_hz=ref["fps"], animation_sha256=info["anim"]["sha256"], bone_sha256=info["bone"]["sha256"],
    )
    return labels, world, checks
