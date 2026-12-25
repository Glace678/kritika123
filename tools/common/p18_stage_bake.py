"""【模块职责】把机主选定的明文关卡 XML 编成独立缓存，内容未变才增量复用。
【上游入口与下游输出】stage-cache-bake 写入门表、索引和压缩页，再原子切换当前代次。
【线程模型与不变量】只允许一个写者，先核对已有代次实际数据，不改选定的原始资源。
【安全修改指南】改增量判断要覆盖同大小改写、损坏缓存以及回到先前代次。"""

from contextlib import contextmanager
import hashlib
import json
import os
from pathlib import Path
import tempfile
import time
import zstandard as zs
from . import p18_stage_index as domain
from .p18_stage_store import (
    ALIGN, ENVELOPE, FMT, MAX, Store, artifact_digests, chd, crc32c, key_for, sha, verify_artifacts,
)

MARKER = "P18_STAGE_CACHE"


def entries(root):
    root = root.resolve(strict=True)
    required = [root / "Database/DBList.xml", root / "Database/StageList.xml"]
    files = required + sorted((root / "Database/Stage").rglob("*.xml"))
    if not 2 <= len(files) <= 4096:
        raise ValueError("普通 Stage XML 数超出本工具范围")
    out = {}
    total = 0
    for p in files:
        if p.is_symlink() or not p.is_file() or not p.resolve().is_relative_to(root):
            raise ValueError("Stage 输入必须是选定目录内的普通文件")
        key = key_for(p.relative_to(root).as_posix())
        st = p.stat()
        if key in out or not 0 < st.st_size <= MAX:
            raise ValueError("重复名称或 XML 大小无效")
        total += st.st_size
        if total > 160 * 1024 * 1024:
            raise ValueError("本次只允许有限的一组普通 XML")
        with p.open("rb") as f:
            pin = hashlib.file_digest(f, "sha256").hexdigest()
        out[key] = (p, {"bytes": st.st_size, "mtime_ns": st.st_mtime_ns, "sha256": pin})
    return out


@contextmanager
def exclusive(root):
    if root.exists() and not root.is_dir():
        raise ValueError("输出需要独立目录")
    root.mkdir(exist_ok=True, mode=0o700)
    marker = root / MARKER
    if not marker.exists():
        if any(root.iterdir()):
            raise ValueError("拒绝写入不是本项目的已有目录")
        with marker.open("x") as f:
            f.write(FMT + "\n")
    if marker.read_text().strip() != FMT:
        raise ValueError("缓存目录身份不符")
    with (root / ".writer").open("a+b") as lock:
        if os.name == "nt":
            import msvcrt

            if lock.tell() == 0:
                lock.write(b"0")
                lock.flush()
            lock.seek(0)
            msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl

            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield


def dictionary(files):
    samples = []
    for name, (p, _) in files.items():
        if not name.startswith("database/stage/"):
            continue
        with p.open("rb") as f:
            samples.append(f.read(4096))
        if len(samples) == 160:
            break
    if len(samples) < 12:
        raise ValueError("首次训练固定 XML 字典需至少 12 个 Stage 样本")
    return zs.train_dictionary(8192, samples).as_bytes()


def one(key, source, old, codec):
    path, facts = source
    previous = old.meta["files"].get(key) if old else None
    if previous and previous["sha256"] == facts["sha256"]:
        return old.blob(key), {**facts, "schema": previous["schema"]}, True
    raw = path.read_bytes()
    if len(raw) != facts["bytes"] or sha(raw) != facts["sha256"]:
        raise ValueError("读取时原件发生变化")
    env = ENVELOPE.pack(
        b"P18Z", len(raw), crc32c(raw), bytes.fromhex(facts["sha256"])
    ) + codec.compress(raw)
    return env, {**facts, "schema": domain.inspect(raw)}, False


def write_pages(folder, files, old, codec):
    records = []
    metadata = {}
    group = None
    offsets = []
    padding = rebuilt = reused = 0
    comp = 0
    with (folder / "pages.bin").open("xb") as pack:
        for key, src in sorted(
            files.items(), key=lambda x: (x[0].rsplit("/", 1)[0], x[0])
        ):
            parent = key.rsplit("/", 1)[0]
            if parent != group:
                pad = (-pack.tell()) % ALIGN
                pack.write(bytes(pad))
                padding += pad
                offsets.append(pack.tell())
                group = parent
            data, item, hit = one(key, src, old, codec)
            off = pack.tell()
            pack.write(data)
            comp += len(data)
            size = len(data)
            row = chd.Record(off, size, size, 0, chd.STORED, chd.WITH_CRC, crc32c(data))
            records.append((key, row))
            metadata[key] = item
            rebuilt += int(not hit)
            reused += int(hit)
    return records, metadata, offsets, comp, padding, rebuilt, reused


def write_all(folder, files, old):
    zdict = old.dictionary if old else dictionary(files)
    (folder / "xml.zdict").write_bytes(zdict)
    codec = zs.ZstdCompressor(
        level=5, dict_data=zs.ZstdCompressionDict(zdict), write_content_size=True
    )
    records, metadata, offsets, comp, padding, rebuilt, reused = write_pages(folder, files, old, codec)
    idx = chd.build(records, 1, folder / "keys.chd")
    result = {
        "format": FMT,
        "dictionary_sha256": sha(zdict),
        "files": metadata,
        "groups": len(offsets),
        "aligned_offsets": offsets,
        "page_bytes": (folder / "pages.bin").stat().st_size,
        "payload_bytes": comp,
        "padding": padding,
        "index": idx,
    }
    gates = ("\n".join(domain.gate_lines(result)) + "\n").encode()
    (folder / "doors.tsv").write_bytes(gates)
    result["gate_table_sha256"] = sha(gates)
    result["gate_table_rows"] = gates.count(b"\n") - 1
    result["artifact_sha256"] = artifact_digests(folder)
    return result, rebuilt, reused


def publish(root, files, old):
    with tempfile.TemporaryDirectory(dir=root, prefix=".stage-") as tmp:
        t = Path(tmp)
        g = t / "generation"
        g.mkdir()
        meta, changed, reused = write_all(g, files, old)
        raw = json.dumps(
            meta, sort_keys=True, ensure_ascii=False, separators=(",", ":")
        ).encode()
        key = sha(raw)
        (g / "manifest.json").write_bytes(raw)
        target = root / key
        if target.exists():
            if (target / "manifest.json").read_bytes() != raw:
                raise ValueError("旧代次身份冲突")
            verify_artifacts(target, meta["artifact_sha256"])
        else:
            g.rename(target)
        head = t / "current.json"
        head.write_text(json.dumps({"format": FMT, "id": key}))
        os.replace(head, root / "current.json")
    return meta, key, changed, reused


def build(source, output, incremental):
    if source.resolve() == output.resolve() or output.resolve().is_relative_to(
        source.resolve()
    ):
        raise ValueError("缓存必须位于原始资源树之外")
    start = time.perf_counter()
    with exclusive(output):
        files = entries(source)
        exists = (output / "current.json").exists()
        if exists and not incremental:
            raise ValueError("已有独立缓存；需要 --incremental")
        old = Store(output) if exists else None
        try:
            if old:
                old.verify_for_reuse()
            prior = old.meta["files"] if old else {}
            equal = files.keys() == prior.keys() and all(
                all(prior[k][f] == v for f, v in data.items())
                for k, (_, data) in files.items()
            )
            if equal:
                meta, key, changed, reused = old.meta, old.folder.name, 0, len(files)
            else:
                meta, key, changed, reused = publish(output, files, old)
        finally:
            if old:
                old.close()
    return {
        "generation": key,
        "files": len(files),
        "rebuilt": changed,
        "reused": reused,
        "seconds": time.perf_counter() - start,
        "raw_bytes": sum(v[1]["bytes"] for v in files.values()),
        "page_bytes": meta["page_bytes"],
        "payload_bytes": meta["payload_bytes"],
        "groups": meta["groups"],
        "alignment": ALIGN,
        "scope": "原始 XML 字节保持；仅限自有私有缓存；不修改游戏索引、启动器或任何保护",
    }
