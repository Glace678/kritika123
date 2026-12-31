# 【模块职责】验证普通关卡 XML 的逐字节回读、拓扑提示和独立纹理流程。
# 【上游入口与下游输出】隔离缓存与普通 JDK 命令行 → 来源、目标、字节与几何证据。
# 【线程模型与不变量】两端读取同一门表；不修改玩家状态，不将 XML 数冒称为地图体数。
# 【安全修改指南】预热测试应保留近门、远门、方向尺度、完整目标元组与真实读取字节。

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
from common.p18_stage_store import ENVELOPE, Store, sha
from kritika_client_toolkit.fast_streaming import chd_hash
from PIL import Image, ImageChops, ImageStat


def command(args):
    out = subprocess.run(
        list(map(str, args)), capture_output=True, text=True, timeout=6
    )
    if out.returncode:
        raise ValueError(out.stderr[-550:] or out.stdout[-550:])
    return out.stdout


def refuse_damaged_reuse(source, cache):
    """同源增量不可对损坏的实际缓存报成功，也不能改写上一次的代次指针。"""
    pointer = (cache / "current.json").read_bytes()
    generation = cache / json.loads(pointer)["id"]
    for name in ("pages.bin", "doors.tsv"):
        target = generation / name
        original = target.read_bytes()
        changed = bytes([original[0] ^ 1]) + original[1:]
        target.write_bytes(changed)
        try:
            try:
                bake.build(source, cache, True)
            except ValueError:
                assert (cache / "current.json").read_bytes() == pointer
            else:
                raise AssertionError("reported a damaged Stage cache as successfully reused: " + name)
        finally:
            target.write_bytes(original)


def proof_cache(d):
    src = d / "source"
    fork = d / "fork"
    cache = d / "cache"
    marker = fork / "Database/Stage/P18Private/Marker.xml"
    start = time.perf_counter()
    cold = bake.build(fork, cache, False)
    noop = bake.build(fork, cache, True)
    refuse_damaged_reuse(fork, cache)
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
        facts = readback_facts(store, src, dirty)
    return {
        "cold": cold,
        "noop": noop,
        "changed_same_mtime_and_size": dirty,
        "readback": facts,
        "total_seconds": time.perf_counter() - start,
    }


def readback_facts(store, src, dirty):
    observed = domain.inventory(store.meta)
    lists = (row["schema"] for row in store.meta["files"].values())
    declared = sum(len(schema["entries"]) for schema in lists if schema["type"] == "StageList")
    assert observed["stage_list_entries"] == declared, "inventory omitted a declared stage list"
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
    reps = [store.blob(key)[ENVELOPE.size :] for key in sorted(store.meta["files"])]
    acc = 0
    tick = time.perf_counter()
    for blob in reps:
        acc += len(store.decoder.decompress(blob))
    decode_s = time.perf_counter() - tick
    return {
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


def run_hint(d, java, store, gate, position, velocity):
    x, z = position
    dx, dz = velocity
    py = domain.hint(store.meta, *gate, x, z, dx, dz)
    classes = os.pathsep.join(map(str, (d / "server.jar", TOOLS.parent.parent / "server/app/lib/*")))
    native = command([
        java, "-XX:ActiveProcessorCount=2", "-cp", classes, "org.jfzr.physics.StagePreloadHintService",
        store.folder / "doors.tsv", store.meta["gate_table_sha256"], *gate, x, z, dx, dz,
    ]).splitlines()
    cli = command([
        sys.executable, TOOLS / "kritika_ctl.py", "stage-stream", "hint", "--cache", d / "cache",
        "--stage", gate[0], "--sector", gate[1], "--gate", gate[2],
        "--position", x, z, "--velocity", dx, dz,
    ])
    observed = json.loads(cli)
    targets = set()
    for dest in py["declared_destinations"]:
        name = (dest["stage"], dest["sector"], dest["gate"])
        targets.update((*name, key, path) for key in dest["stage_xml"] for path in dest["map_refs"])
    assert {tuple(row.split("\t")) for row in native[1:]} == targets
    assert ("eligible=true" in native[0]) == py["eligible"] == observed["eligible"]
    assert -1.0 <= observed["heading_dot"] == py["heading_dot"] <= 1.0
    return {
        "distance": py["distance_source_units"], "heading": py["heading_dot"],
        "eligible": py["eligible"], "exact_target_tuples": len(targets),
        "bytes_really_warmed": observed["warmed_bytes"],
    }


ORACLE_SEEDS = (1808, 2026, 4096)
MIP_LARGE_RGB_RMS_MAX = 16.0
MIP_SMALL_RGB_RMS_MAX = 24.0
MIP_ALPHA_RMS_MAX = 1.0


def hint_cases(gx, gz):
    tiny = math.ulp(0.0)
    near = (gx - 10, gz)
    inside_35 = (math.cos(math.radians(34.99)), math.sin(math.radians(34.99)))
    outside_35 = (math.cos(math.radians(35.01)), math.sin(math.radians(35.01)))
    return [
        (near, (1, 0), True), (near, (-1, 0), False), ((gx - 30, gz), (1, 0), False),
        (near, (1e308, 0), True), (near, (1, 1), False), (near, (tiny, tiny), False),
        (near, (tiny, 0), True), ((gx, gz), (tiny, tiny), True),
        ((gx + 10, gz), (-tiny, 0), True), ((gx + 10, gz), (-1e308, -1e308), False),
        ((-1e300, -1e300), (-1e300, 0), False),
        ((gx - (25.0 - 1e-6), gz), (1, 0), True),
        ((gx - 25.0, gz), (1, 0), False),
        ((gx - (25.0 + 1e-6), gz), (1, 0), False),
        (near, inside_35, True),
        (near, outside_35, False),
    ]


def hint_negative_cases(gx, gz):
    near = (gx - 10, gz)
    return [
        ("zero_velocity", near, (0.0, 0.0)),
        ("nan_position", (math.nan, gz), (1.0, 0.0)),
        ("inf_position", (math.inf, gz), (1.0, 0.0)),
        ("nan_velocity", near, (math.nan, 0.0)),
        ("inf_velocity", near, (math.inf, 0.0)),
    ]


def reject_invalid_hint(d, java, store, gate, label, position, velocity):
    x, z = position
    dx, dz = velocity
    try:
        domain.hint(store.meta, *gate, x, z, dx, dz)
    except ValueError:
        pass
    else:
        raise AssertionError(f"python hint accepted invalid input: {label}")
    classes = os.pathsep.join(
        map(str, (d / "server.jar", TOOLS.parent.parent / "server/app/lib/*"))
    )
    for tag, args in (
        (
            "java",
            [
                java, "-XX:ActiveProcessorCount=2", "-cp", classes,
                "org.jfzr.physics.StagePreloadHintService",
                store.folder / "doors.tsv", store.meta["gate_table_sha256"],
                *gate, x, z, dx, dz,
            ],
        ),
        (
            "cli",
            [
                sys.executable, TOOLS / "kritika_ctl.py", "stage-stream", "hint",
                "--cache", d / "cache", "--stage", gate[0], "--sector", gate[1],
                "--gate", gate[2], "--position", x, z, "--velocity", dx, dz,
            ],
        ),
    ):
        try:
            command(args)
        except ValueError:
            pass
        else:
            raise AssertionError(f"{tag} hint accepted invalid input: {label}")
    return {"case": label, "rejected": True}


def hints(d, java):
    with Store(d / "cache") as store:
        gate, pos, cross, local = source_gate(store)
        checks = hint_cases(*pos)
        rows = [run_hint(d, java, store, gate, p, vector) for p, vector, _ in checks]
        assert [row["eligible"] for row in rows] == [want for _, _, want in checks], rows
        assert abs(rows[4]["heading"] - rows[5]["heading"]) < 1e-15
        rejected = [
            reject_invalid_hint(d, java, store, gate, label, p, vector)
            for label, p, vector in hint_negative_cases(*pos)
        ]
        return {
            "source_gate": gate, "source_position": pos, "cross_stage_sources": cross,
            "same_stage_source_count": local, "java_and_python": rows,
            "rejected_invalid_inputs": rejected,
            "movement_authority": False, "map_bodies": 0,
        }


def parse_oracle_header(header, expected_slots, seed):
    parts = header.strip().split()
    assert len(parts) == 12, f"unexpected chd_oracle header: {header!r}"
    labels = (parts[0], parts[2], parts[4], parts[6], parts[8], parts[10])
    assert labels == ("slots", "conflicts", "readable", "batch", "blocks", "seed"), (
        f"malformed chd_oracle header labels: {header!r}"
    )
    slots, conflicts, readable, batch, blocks, seen_seed = map(int, parts[1::2])
    assert slots == expected_slots and slots > 0, (
        f"oracle slot count mismatch: actual={slots} expected={expected_slots}"
    )
    assert conflicts == 0 and readable == expected_slots, (
        f"oracle integrity failure: conflicts={conflicts} readable={readable}/{expected_slots}"
    )
    assert batch == 1024 and blocks == 1024 and seen_seed == seed, (
        f"oracle parameters mismatch: {header!r} expected seed={seed}"
    )
    return header.strip()


def run_oracle_seed(d, store, keys, expected_slots, seed):
    out = command([d / "chd_oracle", store.folder / "keys.chd", keys, str(seed)])
    ls = out.splitlines()
    assert len(ls) == 3, f"expected 3 oracle lines for seed {seed}, got {len(ls)}"
    verified = parse_oracle_header(ls[0], expected_slots, seed)
    p_toks, h_toks = ls[1].split(), ls[2].split()
    assert p_toks[0] == "canonical_utf8" and h_toks[0] == "prehashed", (
        f"unexpected oracle series names: {p_toks[0]!r}, {h_toks[0]!r}"
    )
    assert int(p_toks[1]) == int(h_toks[1]) > 0, (
        f"oracle digest mismatch for seed {seed}: {p_toks[1]} vs {h_toks[1]}"
    )
    a, b = list(map(int, p_toks[2:])), list(map(int, h_toks[2:]))
    assert len(a) == len(b) == 1024 and min(a) >= 0 and min(b) >= 0
    return {
        "seed": seed,
        "verified": verified,
        "batches": len(a),
        "lookups_per_batch": 1024,
        "canonical_path_median_ns": statistics.median(a) / 1024,
        "prehashed_median_ns": statistics.median(b) / 1024,
    }


def oracle(d, seeds=ORACLE_SEEDS):
    assert len(seeds) >= 2, "oracle requires multiple deterministic seeds"
    with Store(d / "cache") as s:
        keys = d / "keys.txt"
        expected_slots = len(s.meta["files"])
        keys.write_text("\n".join(sorted(s.meta["files"])) + "\n")
        runs = [run_oracle_seed(d, s, keys, expected_slots, seed) for seed in seeds]
        return {
            "verified": runs[0]["verified"],
            "batches": runs[0]["batches"],
            "lookups_per_batch": runs[0]["lookups_per_batch"],
            "canonical_path_median_ns": runs[0]["canonical_path_median_ns"],
            "prehashed_median_ns": runs[0]["prehashed_median_ns"],
            "seeds": list(seeds),
            "runs": runs,
        }


def assert_heldout_rms(errs):
    assert len(errs) > 0, "heldout_rgba_rms must be non-empty"
    for row in errs:
        assert len(row) == 6, f"invalid heldout_rgba_rms entry: {row}"
        w, h, r, g, b, alpha = row
        assert w >= 1 and h >= 1, f"invalid mip dimensions: {(w, h)}"
        channels = (r, g, b, alpha)
        assert all(math.isfinite(v) and v >= 0.0 for v in channels), (
            f"non-finite or negative mip RMS at {w}x{h}: {channels}"
        )
        rgb_limit = MIP_LARGE_RGB_RMS_MAX if (w >= 4 and h >= 4) else MIP_SMALL_RGB_RMS_MAX
        assert max(r, g, b) <= rgb_limit, (
            f"mip {w}x{h} RGB RMS {max(r, g, b):.3f} exceeds bound {rgb_limit}"
        )
        assert alpha <= MIP_ALPHA_RMS_MAX, (
            f"mip {w}x{h} alpha RMS {alpha:.3f} exceeds bound {MIP_ALPHA_RMS_MAX}"
        )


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
    assert_heldout_rms(errs)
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
    if any(isinstance(out.get(k), dict) and "failure" in out[k] for k in checks):
        sys.exit(1)


if __name__ == "__main__":
    main()
