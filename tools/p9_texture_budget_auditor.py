#!/usr/bin/env python3
# 【模块职责】检查 DDS 贴图预算，按完整原始层切除前缀或为给定散列的颜色图预烘缺失层。
# 【上游入口与下游输出】命令行 compile、restore、audit-mips 或 fill-mips 写入新目录；只读首层，永不原位写回。
# 【线程模型与不变量】单进程离线；新旧两条路径均须校验头部、尺寸、哈希及输出边界，未经确认不得自动替换颜色。
# 【安全修改指南（供人类与轻量 AI 阅读）】改格式时运行本脚本 test 和 test_zenith_mips.py，核对 CPU 编码与独立解码。


import argparse, hashlib, json, struct, os
from pathlib import Path
from tempfile import TemporaryDirectory
from p6_assets import js, digest, key


def ensure(ok, why):
    if not ok:
        raise ValueError(why)


BC = {
    b"DXT1": 8,
    b"DXT2": 16,
    b"DXT3": 16,
    b"DXT4": 16,
    b"DXT5": 16,
    b"ATI1": 8,
    b"ATI2": 16,
    b"BC4S": 8,
    b"BC4U": 8,
    b"BC5S": 16,
    b"BC5U": 16,
}
DXGI = {x: 8 if x in (70, 71, 72, 79, 80, 81) else 16 for x in (*range(70, 85), *range(94, 100))}


def inspect(b):
    def u(off):
        return struct.unpack_from("<I", b, off)[0]

    ensure(len(b) >= 128 and b[:4] == b"DDS " and u(4) == 124 and u(76) == 32, "bad header")
    h, w, mips = u(12), u(16), u(28)
    ensure((u(8) & 0x21007) == 0x21007 and u(108) & 0x1000, "incomplete flags")
    ensure(u(24) <= 1 and u(112) == 0, "cube, depth or array not allowed")
    ensure(1 <= h <= 16384 and 1 <= w <= 16384 and 2 <= mips <= max(h, w).bit_length(), "size or mip count")
    mode = b[84:88]
    stride = 0
    block = 0
    start = 128
    if u(80) & 4:
        if mode == b"DX10":
            ensure(len(b) >= 148 and u(132) == 3 and u(136) & 4 == 0 and u(140) == 1, "not DX10 Texture2D")
            block = DXGI.get(u(128), 0)
            start = 148
        else:
            block = BC.get(mode, 0)
        ensure(block > 0, "unknown block compression")
    elif u(80) & 0x40:
        ensure(u(88) == 32, "unknown RGB layout")
        stride = 4
    else:
        raise ValueError("not a supported RGB or BC format")
    levels = []
    for i in range(mips):
        x, y = max(1, w >> i), max(1, h >> i)
        row = ((x + 3) // 4) * block if block else x * stride
        size = row * ((y + 3) // 4 if block else y)
        levels.append((x, y, size, size if block else row))
    ensure(start + sum(l[2] for l in levels) == len(b), "noncanonical or truncated mip chain")
    ensure(u(20) == levels[0][3], "unsupported row padding or size")
    return start, levels


def drop(b, n):
    start, levels = inspect(b)
    ensure(n in (1, 2) and len(levels) > n, "no lower mip")
    cut = start + sum(v[2] for v in levels[:n])
    out = bytearray(b[:start])
    width, height, _, pitch = levels[n]
    struct.pack_into("<III", out, 12, height, width, pitch)
    struct.pack_into("<I", out, 28, len(levels) - n)
    if len(levels) == n + 1:
        struct.pack_into("<I", out, 8, struct.unpack_from("<I", out, 8)[0] & ~0x20000)
        struct.pack_into("<I", out, 108, 0x1000)
    data = bytes(out) + b[cut:]
    if len(levels) > n + 1:
        ensure(inspect(data)[1] == levels[n:], "output layout")
    removed = b[:cut]
    ensure(removed + data[start:] == b, "reversal")
    return data, removed, start


def sha_file(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def safe(root, label):
    name = key(label)
    ensure(name.lower().endswith(".dds"), "path type")
    path = root / name
    ensure(not root.is_symlink() and path.resolve().is_relative_to(root.resolve()), "unsafe output")
    for p in [path, *path.parents]:
        ensure(not p.is_symlink(), "indirect file")
        if p == root:
            break
    return path


def put(root, label, content):
    p = safe(root, label)
    p.parent.mkdir(exist_ok=True, parents=True)
    with p.open("xb") as f:
        f.write(content)
    ensure(sha_file(p) == digest(content), "persisted hash")


def texture_candidates(root, minimum):
    candidates = []
    seen = set()
    full = 0
    total = 0
    for p in root.rglob("*"):
        if p.suffix.lower() != ".dds" or not p.is_file():
            continue
        label = key(p.relative_to(root).as_posix())
        ensure(safe(root, label) == p and label.casefold() not in seen, "duplicate")
        seen.add(label.casefold())
        size = p.stat().st_size
        full += 1
        total += size
        if size >= minimum:
            candidates.append((-size, label))
    return candidates, full, total


def write_reduced_textures(root, out, candidates, top, levels):
    docs = []
    skipped = []
    for neg, label in sorted(candidates)[:top]:
        try:
            ensure(-neg <= 256 * 1024 * 1024, "oversize")
            raw = safe(root, label).read_bytes()
            result, prefix, first = drop(raw, levels)
        except ValueError as ex:
            skipped.append({"path": label, "reason": str(ex)})
            continue
        # Largest individual surface bytes are distinct from the payload of its complete mip chain.
        # BC tails round up to whole blocks; a 75% reduction of the first surface does not imply
        # a 75% reduction of the chain or predict the memory traffic on a real GPU.
        _, chain = inspect(raw)
        put(out / "overlays", label, result)
        put(out / "removed", label, prefix)
        docs.append(
            dict(
                path=label,
                headerBytes=first,
                sha256=digest(raw),
                resultSha256=digest(result),
                prefixSha256=digest(prefix),
                before=len(raw) - first,
                after=len(result) - first,
                originalTopBytes=chain[0][2],
                outputTopBytes=chain[levels][2],
            )
        )
    return docs, skipped


def compile_tree(root, out, top=569, levels=1, minimum=1048576):
    ensure(
        not out.exists() and not out.resolve().is_relative_to(root.resolve()) and not root.is_symlink(),
        "fresh output",
    )
    ensure(1 <= top <= 100000 and levels in (1, 2), "policy")
    candidates, full, total = texture_candidates(root, minimum)
    out.mkdir(parents=True)
    docs, skipped = write_reduced_textures(root, out, candidates, top, levels)
    before = sum(x["before"] for x in docs)
    after = sum(x["after"] for x in docs)
    stats = {
        "dds": full,
        "totalBytes": total,
        "eligible": len(candidates),
        "changed": len(docs),
        "levels": levels,
        "selectedPayloadSaving": 1 - after / before if before else 0,
        "allFileByteSaving": (before - after) / total if total else 0,
        "minimumTopSurfaceSaving": min(
            (1 - x["outputTopBytes"] / x["originalTopBytes"] for x in docs), default=0
        ),
        "minimumPayloadSaving": min((1 - x["after"] / x["before"] for x in docs), default=0),
        "peakPayloadSaving": max((1 - x["after"] / x["before"] for x in docs), default=0),
        "metric": "payload bytes; no claim about frame rate or measured bandwidth",
    }
    (out / "dds-ledger.json").write_bytes(js(dict(stats=stats, files=docs, skipped=skipped)))
    return stats


def restore(root, out):
    ensure(not out.exists() and not out.resolve().is_relative_to(root.resolve()), "separate fresh output")
    meta = root / "dds-ledger.json"
    ensure(not meta.is_symlink() and meta.stat().st_size <= 64 << 20, "metadata")
    rows = json.loads(meta.read_bytes())["files"]
    out.mkdir(parents=True)
    for row in rows:
        name = row["path"]
        h = row["headerBytes"]
        ensure(h in (128, 148), "layout")
        files = [safe(root / f, name) for f in ("overlays", "removed")]
        ensure(all(p.stat().st_size <= 256 << 20 for p in files), "size")
        lo, removed = (p.read_bytes() for p in files)
        ensure(
            digest(lo) == row["resultSha256"] and digest(removed) == row["prefixSha256"], "modified data"
        )
        original = removed + lo[h:]
        ensure(digest(original) == row["sha256"] and inspect(original)[0] == h, "not reversible")
        put(out, name, original)
    return {"restored": len(rows), "SHA256": "PASS"}


def fixture(width, height, codec):
    n = max(width, height).bit_length()
    b = bytearray(148 if codec == b"DX10" else 128)
    b[:4] = b"DDS "
    struct.pack_into("<7I", b, 4, 124, 0xA1007, height, width, 0, 0, n)
    struct.pack_into("<II4s", b, 76, 32, 4, codec)
    struct.pack_into("<I", b, 108, 0x401008)
    if codec == b"DX10":
        struct.pack_into("<5I", b, 128, 98, 3, 0, 1, 0)
    block = 16 if codec == b"DX10" else BC[codec]
    for i in range(n):
        size = ((max(1, width >> i) + 3) // 4) * ((max(1, height >> i) + 3) // 4) * block
        if not i:
            struct.pack_into("<I", b, 20, size)
        b.extend(bytes([i + 52]) * size)
    return bytes(b)


def test():
    with TemporaryDirectory() as d:
        r = Path(d)
        src = r / "in"
        src.mkdir()
        for j, codec in enumerate((b"DXT1", b"DXT5", b"DX10", b"BC5U")):
            (src / f"{j}.dds").write_bytes(fixture(2048, 1024, codec))
        (src / "broken.dds").write_bytes(fixture(31, 13, b"DXT1")[:-3])
        receipts = []
        for levels in [1, 2]:
            o = r / str(levels)
            back = r / ("restored" + str(levels))
            s = compile_tree(src, o, 569, levels, 0)
            assert s["dds"] == 5 and s["changed"] == 4 and s["selectedPayloadSaving"] > 0.74
            assert restore(o, back)["restored"] == 4
            for f in back.rglob("*.dds"):
                assert f.read_bytes() == (src / f.name).read_bytes()
            receipts.append(s)
        return {
            "source": "format-accurate synthetic DDS; no owner DDS supplied",
            "tests": receipts,
            "SHA256": "8/8",
        }


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("mode", choices=["compile", "restore", "test", "audit-mips", "fill-mips"])
    p.add_argument("input", type=Path, nargs="?")
    p.add_argument("output", type=Path, nargs="?")
    p.add_argument("--top", type=int, default=569)
    p.add_argument("--levels", type=int, choices=[1, 2], default=1)
    p.add_argument("--min-bytes", type=int, default=1 << 20)
    p.add_argument("--textures", type=Path, help="explicit RGB usage and SHA-256 manifest")
    a = p.parse_args()
    if a.mode == "test":
        out = test()
    elif not a.input or not a.output:
        p.error("supply input and output paths")
    elif a.mode in ("audit-mips", "fill-mips"):
        from zenith_mips import compile_mips

        if not a.textures:
            p.error("supply --textures with [{path,sha256,usage}] in textures")
        out = compile_mips(a.input, a.output, a.textures, (safe, put, inspect), a.mode == "audit-mips")
    elif a.mode == "restore":
        out = restore(a.input, a.output)
    else:
        out = compile_tree(a.input, a.output, a.top, a.levels, a.min_bytes)
    print(json.dumps(out, indent=2))
