"""【模块职责】用固定内存传输原始 DDS 层和还原块；不解码、不重新压缩。
【上游入口与下游输出】贴图预算编译器传入已验证的 DDS 头、尺寸和路径；生成新区与旋回清单。
【线程模型与不变量】单张第二阶段提交前校验；原始文件只读，处理堆缓存不随贴图大小增长。
【安全修改指南】有截断或记录不符不发出任何恢复件；保持 BC 整块字节、原存档和首层证据不变。
"""
from contextlib import contextmanager
import hashlib
from pathlib import Path
from tempfile import TemporaryDirectory

CHUNK = 256 << 10


def copy_exact(source, destination, length, *checksums):
    remaining = length
    while remaining:
        data = source.read(min(CHUNK, remaining))
        if not data:
            raise ValueError("incomplete DDS range")
        destination.write(data)
        for check in checksums:
            check.update(data)
        remaining -= len(data)


@contextmanager
def pending(destinations):
    """Do not expose partial assets. The caller owns a fresh local result tree."""
    if any(path.exists() for path in destinations):
        raise FileExistsError("DDS destination already exists")
    with TemporaryDirectory(prefix=".dds-", dir=destinations[0].parent) as staging:
        copies = tuple(Path(staging) / str(index) for index in range(len(destinations)))
        yield copies
        for temporary, target in zip(copies, destinations, strict=True):
            temporary.replace(target)


def emit(source, size, cut, header, overlay, removed):
    original_hash = hashlib.sha256()
    kept_hash = hashlib.sha256(header)
    removed_hash = hashlib.sha256()
    targets = (overlay, removed)
    for target in targets:
        target.parent.mkdir(parents=True, exist_ok=True)
    with pending(targets) as (new, prefix):
        with prefix.open("xb") as prefix_out, new.open("xb") as tail_out:
            source.seek(0)
            copy_exact(source, prefix_out, cut, original_hash, removed_hash)
            tail_out.write(header)
            copy_exact(source, tail_out, size - cut, original_hash, kept_hash)
            if source.read(1):
                raise ValueError("DDS grew while reading")
    return original_hash.hexdigest(), kept_hash.hexdigest(), removed_hash.hexdigest()


def rebuild(overlay, removed, destination, row, inspect_header):
    header_size = row["headerBytes"]
    overlay_size = overlay.stat().st_size
    prefix_size = removed.stat().st_size
    length = prefix_size + overlay_size - header_size
    if overlay_size < header_size or prefix_size < header_size:
        raise ValueError("missing DDS part")
    original_hash = hashlib.sha256()
    removed_hash = hashlib.sha256()
    destination.parent.mkdir(parents=True, exist_ok=True)
    with pending((destination,)) as (candidate,):
        with removed.open("rb") as prefix, overlay.open("rb") as tail, candidate.open("xb") as output:
            kept_hash = hashlib.sha256(tail.read(header_size))
            parsed_header_size, _ = inspect_header(prefix.read(148), length)
            if parsed_header_size != header_size:
                raise ValueError("DDS restoration header mismatch")
            prefix.seek(0)
            copy_exact(prefix, output, prefix_size, removed_hash, original_hash)
            copy_exact(tail, output, overlay_size - header_size, kept_hash, original_hash)
            expected = (row["prefixSha256"], row["resultSha256"], row["sha256"])
            actual = (removed_hash.hexdigest(), kept_hash.hexdigest(), original_hash.hexdigest())
            if actual != expected or prefix.read(1) or tail.read(1):
                raise ValueError("modified DDS parts")
