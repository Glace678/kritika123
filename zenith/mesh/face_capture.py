"""【模块职责】从显式授权并追加写入的面部捕获清单只读取得正好所选的完整原件。
【上游入口与下游输出】用于本机工坊和复测；输入清单与明确名称，输出内存字节与 SHA。
【线程模型与不变量】忽略尚未完成的尾行而非解析中途；校验类型、路径、大小与身份；拒绝同名。
【安全修改指南（供人类与轻量 AI 阅读）】绝不开放浏览器任意文件路径，也不把源文件或捕获写回。
"""

import hashlib
import json
from pathlib import PurePosixPath
import re

from .native import MAX_FILE_BYTES
from .rig import require

FACE_MESH = "F_Lolita_Face_001.Mesh"
FACE_CLIP = "F_Lolita_CreatePage_Face.anim"
FACE_BONE = "F_Lolita.bone"
HEAD = "Bip01 Head"


def read_approved_asset(directory, record):
    expected = record["sha256"]
    suffix = PurePosixPath(record["source"]).suffix.lower()
    require(re.fullmatch("[0-9a-f]{64}", expected) is not None, "Manifest digest syntax")
    require(record["kind"] == suffix[1:] and suffix in (".mesh", ".anim", ".dds"), "Unexpected face asset domain")
    require(record["local"] == "face/" + expected + suffix, "Wrong declared extraction route")
    path = directory / record["local"]
    require(path.resolve(strict=True) == path, "Capture route symlinks are not accepted")
    extent = path.stat().st_size
    require(extent == record["bytes"] and 0 < extent <= MAX_FILE_BYTES, "Face file extent")
    blob = path.read_bytes()
    require(hashlib.sha256(blob).hexdigest() == expected, "Capture source digest mismatch")
    return blob


def capture_list(manifest, names):
    path = manifest.resolve(strict=True)
    require(path.name == "selection.jsonl" and 0 < path.stat().st_size <= 128 * 1024 * 1024, "Wrong face manifest")
    wanted = set(names)
    records = {}
    with path.open(encoding="utf-8") as stream:
        for row in stream:
            if not row.endswith("\n"):
                break
            if '"face/' not in row:
                continue
            item = json.loads(row)
            candidate = PurePosixPath(item["source"]).name
            if candidate in wanted:
                require(candidate not in records, "Ambiguous face source in capture")
                records[candidate] = item
    require(set(records) == wanted, "Required original face material not present in complete manifest entries")
    blobs = {name: read_approved_asset(path.parent, record) for name, record in records.items()}
    return blobs, {name: record["sha256"] for name, record in records.items()}
