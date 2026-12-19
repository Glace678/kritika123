# 【模块职责】给离线场景特效补全计划核验唯一资源、依赖闭包、实际贴图及字节指纹。
# 【上游入口与下游输出】地图编译器传入同一次只读版本的已解析依赖图和本地文件索引。
# 【线程模型与不变量】单进程；缺资源、错误描述符、无贴图、模棱两可或不安全输入不能获证。
# 【安全修改指南（供人类与轻量 AI 阅读）】不输出或更改原素材；存在性和像素负载不等于原生渲染判定。

from hashlib import sha256
from pathlib import PurePosixPath
from struct import unpack_from

LIMIT = 64 * 1024 * 1024
MAX_LINKS = 1024


def texture_hash(path):
    with path.open("rb") as stream:
        header = stream.read(128)
        if len(header) != 128 or header[:4] != b"DDS ":
            raise ValueError("bad DDS header")
        size, _, height, width = unpack_from("<4I", header, 4)
        if size != 124 or unpack_from("<I", header, 76)[0] != 32:
            raise ValueError("bad DDS structures")
        if not (0 < min(width, height) <= max(width, height) <= 16384):
            raise ValueError("bad DDS extent")
        # 核验当前可独立计算首层长度的经典压缩格式，不把陌生贴图当作已证。
        block_size = {b"DXT1": 8, b"DXT3": 16, b"DXT5": 16}.get(header[84:88])
        if block_size is None:
            raise ValueError("unverified DDS format")
        first = ((width + 3) // 4) * ((height + 3) // 4) * block_size
        file_size = path.stat().st_size
        if not 128 + first <= file_size <= LIMIT:
            raise ValueError("missing/bounded DDS payload")
        fingerprint = sha256(header)
        count = len(header)
        while count <= LIMIT:
            part = stream.read(256 * 1024)
            if not part:
                break
            count += len(part)
            fingerprint.update(part)
        if count != file_size:
            raise ValueError("DDS size changed")
        return fingerprint.hexdigest()


def asset_proof(effect, graph, index, errors):
    if not effect.endswith(".effectinfo") or effect not in graph:
        raise ValueError("unparsed effect descriptor")
    pending = [effect]
    known = set()
    textures = {}
    while pending:
        name = pending.pop()
        if name in known:
            continue
        if len(known) == MAX_LINKS:
            raise ValueError("descriptor graph limit")
        known.add(name)
        if name not in index or name in errors or index[name].is_symlink():
            raise ValueError("missing/invalid asset: " + name)
        if PurePosixPath(name).suffix == ".dds":
            textures[name] = texture_hash(index[name])
        elif name not in graph:
            raise ValueError("unparsed dependency: " + name)
        else:
            pending.extend(sorted(graph[name] - known))
    if not textures:
        raise ValueError("effect has no validated DDS")
    return {"textures": textures, "closure_size": len(known)}


def attest_candidates(plan, graph, index, errors):
    """Separate resource-backed proposals from planning heuristics; do not install either."""
    proven = {}
    rejected = {}
    for effect in sorted({row["effect"] for row in plan["additions"]}):
        try:
            proven[effect] = asset_proof(effect, graph, index, errors)
        except (ValueError, OSError) as problem:
            rejected[effect] = str(problem)[:180]
    plan["dependencyProof"] = {
        "accepted": sum(row["effect"] in proven for row in plan["additions"]),
        "rejected": sum(row["effect"] in rejected for row in plan["additions"]),
        "effects": proven,
        "failures": rejected,
        "scope": "existing local effect resource and compressed DDS base-level bytes",
    }
