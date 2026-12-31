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
ROOT = TOOLS.parent
for entry in (str(ROOT), str(TOOLS)):
    if entry not in sys.path:
        sys.path.insert(0, entry)
from common import (
    p18_stage_bake as bake,
    p18_stage_index as domain,
    p18_color_mip as color,
)
from common.p18_stage_store import ENVELOPE, Store, sha
from kritika_client_toolkit.fast_streaming import chd_hash
from PIL import Image, ImageChops, ImageStat
from tools.p18_tests.test_l184_diagnostics import (
    WitnessAssertionError,
    assert_close,
    assert_eq,
    assert_ge,
    assert_le,
    assert_true,
    emit_failure_diagnostic,
)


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
                assert_eq(
                    (cache / "current.json").read_bytes(),
                    pointer,
                    check="stage_stream.damaged_cache_pointer_unchanged",
                    case={"file": name},
                )
            else:
                assert_true(
                    False,
                    check="stage_stream.damaged_cache_rejected",
                    expected="ValueError",
                    actual="reused",
                    case={"file": name},
                    message="reported a damaged Stage cache as successfully reused: "
                    + name,
                )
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
    assert_true(
        dirty["generation"] != cold["generation"],
        check="stage_stream.dirty_generation_changed",
        expected=f"!={cold['generation']}",
        actual=dirty["generation"],
    )
    assert_eq(dirty["rebuilt"], 1, check="stage_stream.dirty_rebuilt_count")
    assert_eq(noop["rebuilt"], 0, check="stage_stream.noop_rebuilt_count")
    assert_eq(
        marker.stat().st_size, len(one), check="stage_stream.marker_size_preserved"
    )
    assert_eq(
        marker.stat().st_mtime_ns,
        before.st_mtime_ns,
        check="stage_stream.marker_mtime_preserved",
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
    assert_eq(
        observed["stage_list_entries"],
        declared,
        check="stage_stream.inventory_stage_list_entries",
        message="inventory omitted a declared stage list",
    )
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
    for offset in grouped:
        assert_eq(
            offset % 65536,
            0,
            check="stage_stream.group_offset_64k_aligned",
            case={"offset": offset},
        )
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
    hint_case = {"gate": list(gate), "position": [x, z], "velocity": [dx, dz]}
    assert_eq(
        sorted(tuple(row.split("\t")) for row in native[1:]),
        sorted(targets),
        check="stage_stream.hint_target_tuples",
        case=hint_case,
    )
    assert_eq(
        "eligible=true" in native[0],
        py["eligible"],
        check="stage_stream.hint_native_eligible_parity",
        case=hint_case,
    )
    assert_eq(
        observed["eligible"],
        py["eligible"],
        check="stage_stream.hint_cli_eligible_parity",
        case=hint_case,
    )
    assert_eq(
        observed["heading_dot"],
        py["heading_dot"],
        check="stage_stream.hint_heading_dot_parity",
        case=hint_case,
    )
    assert_ge(
        observed["heading_dot"],
        -1.0,
        check="stage_stream.hint_heading_dot_lower",
        case=hint_case,
    )
    assert_le(
        observed["heading_dot"],
        1.0,
        check="stage_stream.hint_heading_dot_upper",
        case=hint_case,
    )
    return {
        "distance": py["distance_source_units"], "heading": py["heading_dot"],
        "eligible": py["eligible"], "exact_target_tuples": len(targets),
        "bytes_really_warmed": observed["warmed_bytes"],
    }


def hint_cases(gx, gz):
    tiny = math.ulp(0.0)
    near = (gx - 10, gz)
    return [
        (near, (1, 0), True), (near, (-1, 0), False), ((gx - 30, gz), (1, 0), False),
        (near, (1e308, 0), True), (near, (1, 1), False), (near, (tiny, tiny), False),
        (near, (tiny, 0), True), ((gx, gz), (tiny, tiny), True),
        ((gx + 10, gz), (-tiny, 0), True), ((gx + 10, gz), (-1e308, -1e308), False),
        ((-1e300, -1e300), (-1e300, 0), False),
    ]


def hints(d, java):
    with Store(d / "cache") as store:
        gate, pos, cross, local = source_gate(store)
        checks = hint_cases(*pos)
        rows = [run_hint(d, java, store, gate, pos, vector) for pos, vector, _ in checks]
        assert_eq(
            [row["eligible"] for row in rows],
            [want for _, _, want in checks],
            check="stage_stream.hint_cases_eligible",
            case={"gate": list(gate), "rows": rows},
        )
        assert_close(
            rows[5]["heading"],
            rows[4]["heading"],
            abs_tol=1e-15,
            strict=True,
            check="stage_stream.hint_subnormal_heading_parity",
            case={"gate": list(gate)},
        )
        return {
            "source_gate": gate, "source_position": pos, "cross_stage_sources": cross,
            "same_stage_source_count": local, "java_and_python": rows,
            "movement_authority": False, "map_bodies": 0,
        }


def oracle(d):
    with Store(d / "cache") as s:
        keys = d / "keys.txt"
        keys.write_text("\n".join(sorted(s.meta["files"])) + "\n")
        out = command([d / "chd_oracle", s.folder / "keys.chd", keys, "1808"])
        ls = out.splitlines()
        a, b = (list(map(int, x.split()[2:])) for x in ls[1:])
        assert_eq(
            len(a),
            1024,
            check="stage_stream.chd_oracle_canonical_batches",
            seed=1808,
        )
        assert_eq(
            len(b),
            1024,
            check="stage_stream.chd_oracle_prehashed_batches",
            seed=1808,
        )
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
    assert_eq(
        sha(original),
        "aa517122736913849acf33f8da64ebe901acad30f87f58f1e243ffe40b319be3",
        check="stage_stream.texture_source_sha256",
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
    assert_eq(ls, levels, check="stage_stream.texture_mip_levels")
    assert_eq(at, start, check="stage_stream.texture_data_offset")
    assert_eq(
        baked[128:148],
        original[128:148],
        check="stage_stream.texture_dx10_header",
    )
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
            env = emit_failure_diagnostic(e, check=f"stage_stream.{key}")
            out[key] = {"failure": str(e)[-600:], "error_type": type(e).__name__}
            out.setdefault("diagnostics", []).append(env)
        out["seconds"] = time.perf_counter() - start
        (d / "proof.json").write_text(json.dumps(out, indent=2, allow_nan=False) + "\n")
    print(json.dumps(out, allow_nan=False))
    if out.get("diagnostics"):
        sys.exit(1)


if __name__ == "__main__":
    main()
