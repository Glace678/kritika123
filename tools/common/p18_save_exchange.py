"""【职责】把一份已确认的一人存档分成不可变传输对象；先写块后原子发布清单，不发送个人数据。
【上下游】可在机主选定的私有目录做差分同步；导入坚持整块、整档、归属与清单核验。
【不变量】不收第三方路径或云端运行指令。相同块两次导出不重写。不修改任何云权限。
【修改指南】本机显式选定的传输目录不能是游戏目录；使用任何云服务前分别确认接收者和包含的领域。
"""

import hashlib
import json
import os
from pathlib import Path
import re
import tempfile
from .p18_save_chunks import EXTRA_MAX, libraries, pack, transaction, unpack
from .p18_save_projection import LIMIT, canonical, decode, encode

HEX = re.compile(r"[0-9a-f]{64}")


def folder(p):
    p = Path(p)
    if p.is_symlink():
        raise ValueError("not a regular private exchange directory")
    p.mkdir(parents=True, exist_ok=True, mode=0o700)
    if not p.is_dir():
        raise ValueError("invalid exchange directory")
    return p


def match_existing(path, data, conflict):
    if path.is_symlink() or not path.is_file():
        raise ValueError(conflict)
    if path.stat().st_size != len(data) or path.read_bytes() != data:
        raise ValueError(conflict)
    return False


def publish_immutable(path, data, conflict):
    if path.is_symlink() or path.exists():
        return match_existing(path, data, conflict)
    fd, name = tempfile.mkstemp(dir=path.parent, prefix=".p18-save-", suffix=".tmp")
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        try:
            # Atomic create, not replace. A concurrent equal object is not a new write by us.
            os.link(name, path)
        except FileExistsError:
            return match_existing(path, data, conflict)
        return True
    finally:
        Path(name).unlink(missing_ok=True)


def export(vault, owner, snap, target):
    raw, sha = unpack(vault, owner, snap)
    base = folder(target)
    parts = []
    written = 0
    new_files = []
    with transaction(vault):
        current = vault.execute(
            "SELECT sha256 FROM snapshot WHERE owner=? AND id=?", (owner, snap)
        ).fetchone()
        if current != (sha,):
            raise ValueError("snapshot expired before transport export")
        q = "SELECT p.pos,c.h,c.raw_size,c.packed FROM part p JOIN chunk c ON p.h=c.h WHERE p.snap=? ORDER BY p.pos"
        for pos, key, n, data in vault.execute(q, (snap,)):
            full = base / (key + ".zst")
            if publish_immutable(full, data, "refusing to overwrite a different immutable object"):
                written += len(data)
                new_files.append(full.name)
            parts.append([key, n, hashlib.sha256(data).hexdigest(), len(data)])
    manifest = {
        "format": "P18-CAS-1",
        "owner": owner,
        "snapshot": snap,
        "sha256": sha,
        "bytes": len(raw),
        "parts": parts,
    }
    data = canonical(manifest) + b"\n"
    name = "snapshot-" + str(snap) + "-" + sha[:16] + ".json"
    path = base / name
    publish_immutable(path, data, "different existing generation manifest")
    return dict(
        manifest=name,
        manifest_sha256=hashlib.sha256(data).hexdigest(),
        new_objects=new_files,
        new_compressed_payload_bytes=written,
        manifest_bytes=len(data),
        logical_bytes=len(raw),
        parts=len(parts),
    )


def restore_exchange(vault, owner, path, expected):
    path = Path(path)
    if (
        path.is_symlink()
        or not path.is_file()
        or not 0 < path.stat().st_size < 2 * 1024**2
    ):
        raise ValueError("select a bounded generation manifest")
    b = path.read_bytes()
    if not HEX.fullmatch(expected) or hashlib.sha256(b).hexdigest() != expected:
        raise ValueError("generation manifest does not match independent SHA-256")
    m = json.loads(b)
    if (
        m["format"] != "P18-CAS-1"
        or m["owner"] != owner
        or not 0 < m["bytes"] <= LIMIT
        or len(m["parts"]) > 8192
    ):
        raise ValueError("unrecognized owner generation")
    b3, zstd = libraries()
    decoder = zstd.ZstdDecompressor()
    raw = bytearray()
    for part in m["parts"]:
        raw.extend(read_part(path.parent, part, len(raw), m["bytes"], b3, zstd, decoder))
    if len(raw) != m["bytes"] or hashlib.sha256(raw).hexdigest() != m["sha256"]:
        raise ValueError("transported owner save does not match its manifest")
    doc = decode(bytes(raw).splitlines(keepends=True))
    if doc["owner"] != owner:
        raise ValueError("role in save body differs")
    return pack(vault, owner, encode(doc))


def read_part(base, part, prior_size, total, b3, zstd, decoder):
    key, n, sha, size = part
    if (
        not HEX.fullmatch(key)
        or not HEX.fullmatch(sha)
        or not 0 < n <= EXTRA_MAX
        or not 0 < size <= EXTRA_MAX
    ):
        raise ValueError("invalid generation part metadata")
    obj = base / (key + ".zst")
    if obj.is_symlink() or not obj.is_file() or obj.stat().st_size != size:
        raise ValueError("missing immutable chunk")
    data = obj.read_bytes()
    if hashlib.sha256(data).hexdigest() != sha or zstd.frame_content_size(data) != n:
        raise ValueError("transported chunk SHA-256 or declared length differs")
    out = decoder.decompress(data, max_output_size=n, allow_extra_data=False)
    if len(out) != n or prior_size + n > total or b3(out).hexdigest() != key:
        raise ValueError("decompressed transport object mismatch")
    return out
