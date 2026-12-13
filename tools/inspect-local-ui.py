"""Inspect an owner's local Flash UI entry point without running or modifying any game code.
The compiled client and SWF remain local. Only container geometry, tag counts, hash and supported
configuration-key presence are reported; these are not proof of rendering or end-to-end GFx behavior."""

import argparse, collections, hashlib, json, struct, zlib
from pathlib import Path

LIMIT = 128 * 1024**2


def load_local(file, maximum=LIMIT):
    p = Path(file)
    if not p.is_file() or not 0 < p.stat().st_size <= maximum:
        raise ValueError("missing file or oversized input")
    return p.read_bytes()


def read_swf_body(raw):
    if len(raw) < 14 or raw[:3] not in (b"FWS", b"CWS"):
        raise ValueError("expected an FWS or CWS container")
    length = struct.unpack_from("<I", raw, 4)[0]
    if not 14 <= length <= LIMIT:
        raise ValueError("unsupported expanded length")
    if raw[:3] == b"CWS":
        dec = zlib.decompressobj()
        body = dec.decompress(raw[8:], length - 8 + 1)
        if not dec.eof or dec.unconsumed_tail or dec.unused_data or len(body) != length - 8:
            raise ValueError("invalid or overlong compressed body")
    else:
        body = raw[8:]
        if len(body) != length - 8:
            raise ValueError("file length does not match header")
    return length, body


def count_swf_tags(body, start):
    kinds = collections.Counter()
    root = collections.Counter()

    def tags(start, end, depth=0):
        if depth > 64:
            raise ValueError("nesting exceeds supported limits")
        pos = start
        while pos < end:
            if pos + 2 > end:
                raise ValueError("truncated tag header")
            h = struct.unpack_from("<H", body, pos)[0]
            pos += 2
            size = h & 63
            typ = h >> 6
            if size == 63:
                if pos + 4 > end:
                    raise ValueError("truncated long header")
                size = struct.unpack_from("<I", body, pos)[0]
                pos += 4
            if pos + size > end:
                raise ValueError("truncated tag")
            kinds[typ] += 1
            if depth == 0:
                root[typ] += 1
            if typ == 0:
                if size or pos != end:
                    raise ValueError("data after end tag")
                return
            if typ == 39:
                if size < 6:
                    raise ValueError("invalid sprite")
                tags(pos + 4, pos + size, depth + 1)
            pos += size
        raise ValueError("missing end tag")

    tags(start, len(body))
    return root, kinds


def swf(raw):
    length, body = read_swf_body(raw)
    bits = body[0] >> 3
    if not 1 <= bits <= 31:
        raise ValueError("malformed RECT")
    first = (5 + 4 * bits + 7) // 8
    if len(body) < first + 6:
        raise ValueError("truncated frame header")
    rate, frames = struct.unpack_from("<HH", body, first)
    root, kinds = count_swf_tags(body, first + 4)
    return {
        "container": raw[:3].decode(),
        "version": raw[3],
        "bytes": len(raw),
        "expanded_bytes": length,
        "root_frames": frames,
        "fps": rate / 256,
        "sprites": kinds[39],
        "init_action_tags": kinds[59],
        "root_actions": root[12],
        "all_actions": kinds[12],
        "diagnostic_marker_present": b"__codexProbe" in body or "__codexProbe".encode("utf-16le") in body,
        "sha256": hashlib.sha256(raw).hexdigest(),
    }


def exe(raw):
    if raw[:2] != b"MZ" or len(raw) < 64:
        raise ValueError("not an executable")
    off = struct.unpack_from("<I", raw, 0x3C)[0]
    if off + 24 > len(raw) or raw[off : off + 4] != b"PE\0\0":
        raise ValueError("invalid PE header")
    lower = raw.lower()
    keys = {}
    for key in ("main.swf", "uilogenable", "uilogfilebasename", "defaulthigh.xml", "__codexprobe"):
        asw = lower.find(key.encode("utf-16le"))
        asc = lower.find(key.encode("ascii"))
        keys[key] = {"found": asw >= 0 or asc >= 0}
    return {"sha256": hashlib.sha256(raw).hexdigest(), "bytes": len(raw), "recognized_key_strings": keys}


def self_test():
    plain = bytes([8, 0]) + struct.pack("<HH", 40 * 256, 1) + b"\0\0"
    un = b"FWS" + bytes([8]) + struct.pack("<I", len(plain) + 8) + plain
    co = b"CWS" + un[3:8] + zlib.compress(plain)
    assert swf(un)["root_frames"] == 1 and swf(co)["fps"] == 40
    for b in (co[:-1], co + b"junk", un + b"x", b"FWS", b"CWS" + co[3:8] + zlib.compress(plain + b"x")):
        try:
            swf(b)
        except ValueError:
            pass
        else:
            raise AssertionError("accepted invalid fixture")
    return {"self_test": True}


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--swf")
    p.add_argument("--exe")
    p.add_argument("--self-test", action="store_true")
    a = p.parse_args()
    out = self_test() if a.self_test else {}
    if a.swf:
        out["ui"] = swf(load_local(a.swf))
    if a.exe:
        out["client"] = exe(load_local(a.exe))
    if not out:
        p.error("specify --swf, --exe, or --self-test")
    print(json.dumps(out, indent=2))
