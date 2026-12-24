"""单轮 Phase 18 文件/拓扑/像素见证；不将 568 普通 XML 冒称为 568 个地图体。"""

import argparse
import hashlib
import json
import math
import os
from pathlib import Path
import statistics
import struct
import subprocess
import sys
import time

TOOLS = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(TOOLS))
from common import (
    p18_stage_bake as bake,
    p18_stage_index as domain,
    p18_color_mip as color,
)
from common.p18_stage_store import Store, sha
from kritika_client_toolkit.fast_streaming import chd_hash
from PIL import Image, ImageChops, ImageStat


def command(args):
    out = subprocess.run(
        list(map(str, args)), capture_output=True, text=True, timeout=6
    )
    if out.returncode:
        raise ValueError(out.stderr[-550:] or out.stdout[-550:])
    return out.stdout


def proof_cache(d):
    src = d / "source"
    fork = d / "fork"
    cache = d / "cache"
    marker = fork / "Database/Stage/P18Private/Marker.xml"
    start = time.perf_counter()
    cold = bake.build(fork, cache, False)
    noop = bake.build(fork, cache, True)
    before = marker.stat()
    one = marker.read_bytes()
    if one.count(b"fixture-A") != 1:
        raise ValueError("expected independently authored A fixture")
    marker.write_bytes(one.replace(b"fixture-A", b"fixture-B"))
    os.utime(marker, ns=(before.st_atime_ns, before.st_mtime_ns))
    dirty = bake.build(fork, cache, True)
    assert (
        dirty["generation"] != cold["generation"]
        and dirty["rebuilt"] == 1
        and noop["rebuilt"] == 0
    )
    assert (
        marker.stat().st_size == len(one)
        and marker.stat().st_mtime_ns == before.st_mtime_ns
    )
    with Store(cache) as store:
        observed = domain.inventory(store.meta)
        stock_total = 0
        combined = hashlib.sha256()
        case_count = 0
        begin = time.perf_counter()
        for k, (orig, _) in sorted(bake.entries(src).items()):
            data = store.read(k)
            raw = orig.read_bytes()
            if data != raw:
                raise ValueError("original bytes differ: " + k)
            combined.update(k.encode() + b"\0" + hashlib.sha256(data).digest())
            stock_total += len(raw)
            case_count += 1
        paired_s = time.perf_counter() - begin
        grouped = store.meta["aligned_offsets"]
        assert all(o % 65536 == 0 for o in grouped)
        reps = []
        acc = 0
        for k in sorted(store.meta["files"]):
            from common.p18_stage_store import ENVELOPE

            reps.append(store.blob(k)[ENVELOPE.size :])
        tick = time.perf_counter()
        for blob in reps:
            acc += len(store.decoder.decompress(blob))
        decode_s = time.perf_counter() - tick
        facts = {
            "crc_backend": str(chd_hash.backend),
            "crc_standard": hex(chd_hash.crc32c(b"123456789")),
            "canonical_key_count": len(store.meta["files"]),
            "source_inputs": case_count,
            "original_bytes_exact": stock_total,
            "original_corpus_sha256": combined.hexdigest(),
            "checked_source_and_cache_seconds": paired_s,
            "dictionary_bytes": len(store.dictionary),
            "pure_decode_bytes": acc,
            "pure_decoder_MB_s": acc / decode_s / 1e6,
            "index_proof": store.meta["index"],
            "group_offsets_aligned": len(grouped),
            "private_gate_table_rows": store.meta["gate_table_rows"],
            "raw_page_ratio": dirty["raw_bytes"] / dirty["page_bytes"],
            "payload_ratio": dirty["raw_bytes"] / dirty["payload_bytes"],
            "padding": store.meta["padding"],
            "inventory_including_one_synthetic_fixture": observed,
        }
    return {
        "cold": cold,
        "noop": noop,
        "changed_same_mtime_and_size": dirty,
        "readback": facts,
        "total_seconds": time.perf_counter() - start,
    }


def source_gate(s):
    routes, points, refs, files = domain.graph(s.meta)
    local = []
    cross = []
    for start, ends in sorted(routes.items()):
        if len(points.get(start, set())) != 1:
            continue
        if not any(files.get(to[0]) and refs.get(to[:2]) for to in ends):
            continue
        (cross if any(to[0] != start[0] for to in ends) else local).append(start)
    chosen = (cross or local)[0]
    return chosen, list(points[chosen])[0], len(cross), len(local)


def hints(d, java):
    with Store(d / "cache") as s:
        gate, pos, cross, local = source_gate(s)
        gx, gz = pos
        rows = []
        for x, z, dx, dz in [
            (gx - 10, gz, 1, 0),
            (gx - 10, gz, -1, 0),
            (gx - 30, gz, 1, 0),
            (gx - 10, gz, 1e308, 0),
        ]:
            py = domain.hint(s.meta, *gate, x, z, dx, dz)
            assert math.isfinite(py["heading_dot"])
            args = [
                java,
                "-XX:ActiveProcessorCount=2",
                "-cp",
                os.pathsep.join(
                    [
                        str(d / "server.jar"),
                        str(TOOLS.parent.parent / "server/app/lib/*"),
                    ]
                ),
                "org.jfzr.physics.StagePreloadHintService",
                s.folder / "doors.tsv",
                s.meta["gate_table_sha256"],
                *gate,
                x,
                z,
                dx,
                dz,
            ]
            actual = command(args).splitlines()
            want = {
                (p["stage"], p["sector"], p["gate"], k, m)
                for p in py["declared_destinations"]
                for k in p["stage_xml"]
                for m in p["map_refs"]
            }
            got = {tuple(x.split("\t")) for x in actual[1:]}
            assert got == want and (("eligible=true" in actual[0]) == py["eligible"])
            cli = [
                sys.executable,
                TOOLS / "kritika_ctl.py",
                "stage-stream",
                "hint",
                "--cache",
                d / "cache",
                "--stage",
                gate[0],
                "--sector",
                gate[1],
                "--gate",
                gate[2],
                "--position",
                x,
                z,
                "--velocity",
                dx,
                dz,
            ]
            obs = json.loads(command(cli))
            rows.append(
                {
                    "distance": py["distance_source_units"],
                    "heading": py["heading_dot"],
                    "eligible": py["eligible"],
                    "exact_target_tuples": len(got),
                    "bytes_really_warmed": obs["warmed_bytes"],
                }
            )
        assert [v["eligible"] for v in rows] == [True, False, False, True]
        return {
            "source_gate": gate,
            "source_position": pos,
            "cross_stage_sources": cross,
            "same_stage_source_count": local,
            "java_and_python": rows,
            "movement_authority": False,
            "map_bodies": 0,
        }


def oracle(d):
    with Store(d / "cache") as s:
        keys = d / "keys.txt"
        keys.write_text("\n".join(sorted(s.meta["files"])) + "\n")
        out = command([d / "chd_oracle", s.folder / "keys.chd", keys, "1808"])
        ls = out.splitlines()
        a, b = (list(map(int, x.split()[2:])) for x in ls[1:])
        assert len(a) == len(b) == 1024
        return {
            "verified": ls[0],
            "batches": len(a),
            "lookups_per_batch": 1024,
            "canonical_path_median_ns": statistics.median(a) / 1024,
            "prehashed_median_ns": statistics.median(b) / 1024,
            "single_seed": 1808,
        }


def texture(d):
    original = (d / "gli-srgb-original.dds").read_bytes()
    assert (
        sha(original)
        == "aa517122736913849acf33f8da64ebe901acad30f87f58f1e243ffe40b319be3"
    )
    start, levels = color.layout(original)
    w, h, _, sz = levels[0]
    head = bytearray(original[:start])
    struct.pack_into("<I", head, 8, struct.unpack_from("<I", head, 8)[0] & ~0x20000)
    struct.pack_into("<I", head, 20, sz)
    struct.pack_into("<I", head, 28, 1)
    struct.pack_into("<I", head, 108, 0x1000)
    source = d / "single-copy.dds"
    source.write_bytes(bytes(head) + original[start : start + sz])
    native = d / "mip_bake"
    target = d / "recomputed.dds"
    r = json.loads(
        command(
            [
                sys.executable,
                TOOLS / "kritika_ctl.py",
                "color-mip",
                "--source",
                source,
                "--encoder",
                native,
                "--encoder-sha",
                sha(native.read_bytes()),
                "--output",
                target,
            ]
        )
    )
    baked = target.read_bytes()
    at, ls = color.layout(baked)
    assert ls == levels and at == start and baked[128:148] == original[128:148]
    errs = []
    for w, h, o, n in ls[1:]:
        a = Image.frombytes("RGBA", (w, h), baked[o : o + n], "bcn", (1, "DXT1"))
        b = Image.frombytes("RGBA", (w, h), original[o : o + n], "bcn", (1, "DXT1"))
        err = ImageStat.Stat(ImageChops.difference(a, b)).rms
        errs.append([w, h, *err])
    return {
        "public_source_sha256": sha(original),
        "source_kind": "public GLI complete texture; single-level private derivative",
        "top_payload_bytes": sz,
        "native_result": r,
        "retained_dx10_srgb_header": True,
        "heldout_rgba_rms": errs,
        "comparison_not_native_game_texture": True,
    }


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--directory", type=Path, required=True)
    p.add_argument("--java", type=Path, required=True)
    a = p.parse_args()
    start = time.perf_counter()
    d = a.directory
    out = {}
    checks = {
        "cache": lambda: proof_cache(d),
        "hints": lambda: hints(d, a.java),
        "native_chd": lambda: oracle(d),
        "texture": lambda: texture(d),
    }
    for key, fn in checks.items():
        try:
            out[key] = fn()
        except Exception as e:
            out[key] = {"failure": str(e)[-600:], "error_type": type(e).__name__}
        out["seconds"] = time.perf_counter() - start
        (d / "proof.json").write_text(json.dumps(out, indent=2, allow_nan=False) + "\n")
    print(json.dumps(out, allow_nan=False))


if __name__ == "__main__":
    main()
