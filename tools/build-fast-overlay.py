#!/usr/bin/env python3
# 【模块职责】生成、校验和回滚独立图形配置覆盖层。
# 【上游入口与下游输出】命令行读取显式资源与规格目录，只在用户指定的独立输出中生成文件。
# 【线程模型与不变量】单进程先预检路径，再写完整目录；不覆盖游戏源资源。
# 【安全修改指南（供人类与轻量 AI 阅读）】回归使用临时目录，必须辨别目录重叠、生成文件改动及正常还原。
"""Generate, verify, or roll back a private client overlay without changing Resource."""

from __future__ import annotations

import argparse
import tempfile
import uuid
from pathlib import Path
from unittest import TestCase

from fast_overlay_catalogs import (
    BUILD,
    DB,
    EMPTY_DROP_RULE_XML,
    ET,
    FONT,
    GPU_PRESETS,
    GPU_TABLE,
    LAUNCH_VERIFY,
    MANIFEST,
    MIB,
    OWNED,
    SPECS,
    ZH_FONT,
    database_evidence,
    dedup_map_schedule,
    dedup_preload,
    digest,
    gpu_models,
    index_paths,
    json,
    modern_gpu_table,
    no_links,
    prepare_overlay_locale,
    read_overlay_evidence,
    require,
    shutil,
    source_only,
    tuned_preset,
    xml,
    xml_bytes,
)
from p4_engine import manifest_json


def write_overlay_manifest(
    resource, dest, locale, live_sources, outputs, evidence, counts, fmt, database, trim_count, peers
):
    for rel, sha in live_sources.items():
        require(digest(source_only(resource, rel)) == sha, f"source changed during build: {rel}")
    spec_bytes_saved = sum(
        live_size(resource, DB + x) - (dest / "Database" / x).stat().st_size
        for x in ("GlobalPreloading.xml", "MapRenderTimeInfo.xml", FONT, "DropRuleInfos.xml")
        if f"Database/{x}" in outputs
    )
    live_path = dest / LAUNCH_VERIFY
    live_path.write_text(
        "".join(f"{v['sha256']}  {k}\n" for k, v in sorted(outputs.items())),
        encoding="ascii",
        newline="\n",
    )
    manifest = {
        "schema": 1,
        "client_build_sha256": BUILD,
        "locale": locale,
        "files": outputs,
        "launch_manifest_sha256": digest(live_path),
        "source_hashes": live_sources,
        "spec_hashes": evidence,
        "gpu_table": counts,
        "preloading": fmt,
        "database_review": database,
        "trim_count": trim_count,
        "estimated_parse_input_bytes_avoided": spec_bytes_saved,
        "overlay_payload_bytes": sum(x["bytes"] for x in outputs.values()),
        "companion_storage": peers,
    }
    (dest / MANIFEST).write_bytes(manifest_json(manifest))
    verify(dest)
    return manifest


def prepare(resource, spec, dest, locale, hardlink, asset_index, models=None, trim_drop_rules=False):
    evidence, db_spec_path = read_overlay_evidence(resource, spec)
    live_sources = {}
    outputs = {}
    peers = {}
    fmt = {}

    def read(relative):
        path = source_only(resource, relative)
        live_sources[relative] = digest(path)
        return path

    def write(rel, payload):
        path = dest / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(payload)
        outputs[rel] = {"sha256": digest(path), "bytes": path.stat().st_size}
        return path

    gpu, counts = modern_gpu_table(read("AppleMain/" + GPU_TABLE), models or gpu_models())
    write(GPU_TABLE, gpu)
    for name in GPU_PRESETS:
        write(name, tuned_preset(read("AppleMain/" + name)))
    database = database_evidence(read(DB + "DBList.xml"), db_spec_path)
    trim_count = 0
    if trim_drop_rules:
        read(DB + "DropRuleInfos.xml")
        write("Database/DropRuleInfos.xml", xml_bytes(EMPTY_DROP_RULE_XML, "utf-16le", b"\xff\xfe"))
        trim_count = 1
    for name, cleanup in (
        ("GlobalPreloading.xml", dedup_preload),
        ("MapRenderTimeInfo.xml", dedup_map_schedule),
    ):
        updated, rec = cleanup(read(DB + name), asset_index)
        fmt[name] = rec
        if updated is not None:
            write("Database/" + name, updated)

    prepare_overlay_locale(locale, read, write, dest, hardlink, live_sources, outputs, peers, fmt)
    return write_overlay_manifest(
        resource, dest, locale, live_sources, outputs, evidence, counts, fmt, database, trim_count, peers
    )


def live_size(resource, rel):
    return source_only(resource, rel).stat().st_size


def verify(root):
    root = no_links(root)
    manifest_path = source_only(root, MANIFEST)
    require(manifest_path.stat().st_size < MIB, "oversized overlay manifest")
    x = json.loads(manifest_path.read_bytes())
    require(
        x.get("schema") == 1 and x["client_build_sha256"] == BUILD,
        "unmanaged/wrong-version overlay folder",
    )
    require({GPU_TABLE, *GPU_PRESETS} <= x["files"].keys() <= OWNED, "unexpected file inventory")
    if x["locale"] == "zh-Hans":
        require(
            {"Database/" + FONT, "Database/" + ZH_FONT} <= x["files"].keys(),
            "missing co-located Chinese font companion",
        )
    else:
        require(
            not ({"Database/" + FONT, "Database/" + ZH_FONT} & x["files"].keys()),
            "language cover requires explicit zh-Hans choice",
        )
    actual = set()
    for p in root.rglob("*"):
        no_links(p)
        if p.is_file():
            actual.add(p.relative_to(root).as_posix())
    require(actual == set(x["files"]) | {MANIFEST, LAUNCH_VERIFY}, "untracked/missing overlay files")
    rows = []
    for rel, entry in sorted(x["files"].items()):
        p = source_only(root, rel)
        require(
            p.stat().st_size == entry["bytes"] and digest(p) == entry["sha256"],
            f"overlay bytes changed: {rel}",
        )
        rows.append(f"{entry['sha256']}  {rel}\n")
    proof = source_only(root, LAUNCH_VERIFY)
    require(
        proof.read_bytes() == "".join(rows).encode("ascii")
        and digest(proof) == x["launch_manifest_sha256"],
        "launch manifest mismatch",
    )
    return x


def publish_locked(resource, spec, out, locale, hardlink, asset_index, models, trim_drop_rules=False):
    old = out.with_name(out.name + ".previous")
    no_links(old)
    if out.exists():
        before = verify(out)  # Refuse unowned or manually changed active trees.
    else:
        before = None
    with tempfile.TemporaryDirectory(prefix=".p4-overlay-", dir=out.parent) as temp:
        stage = Path(temp) / "candidate"
        stage.mkdir()
        x = prepare(
            resource, spec, stage, locale, hardlink, asset_index, models, trim_drop_rules=trim_drop_rules
        )
        if before == x:
            return x, "unchanged"
        require(not old.exists(), "previous overlay kept; use --rollback or move it yourself")
        if before is not None:
            out.rename(old)
        try:
            stage.rename(out)
        except BaseException:
            if before is not None:
                old.rename(out)
            raise
    return x, "published"


def run_locked(out, action):
    out = no_links(out)
    lock = no_links(out.with_name(out.name + ".build.lock"))
    # Close an exclusive-create lock file before altering directory names on NTFS.
    with lock.open("xb"):
        pass
    try:
        return action()
    finally:
        lock.unlink()


def build(
    resource,
    spec,
    out,
    locale=None,
    hardlink=False,
    asset_index=None,
    models=None,
    trim_drop_rules=False,
):
    resource = no_links(resource)
    spec = no_links(spec) if spec is not None else None
    out = no_links(out)
    for root in [r for r in (resource, spec) if r is not None]:
        require(
            root.is_dir() and not (root == out or root in out.parents or out in root.parents),
            "output and all source trees must be disjoint",
        )
    require(out.parent.is_dir() and not out.name.endswith(".previous"), "bad output path")
    return run_locked(
        out,
        lambda: publish_locked(
            resource, spec, out, locale, hardlink, asset_index, models, trim_drop_rules=trim_drop_rules
        ),
    )


def rollback(out):
    out = no_links(out)
    old = no_links(out.with_name(out.name + ".previous"))

    def swap():
        verify(out)
        previous = verify(old)
        saved = out.with_name("." + out.name + ".replaced-" + uuid.uuid4().hex)
        out.rename(saved)
        try:
            old.rename(out)
        except BaseException:
            saved.rename(out)
            raise
        # Preserve the replaced generation; rollback is reversible too.
        saved.rename(old)
        return previous

    return run_locked(out, swap)


def write_overlay_test_inputs(root):
    res = root / "Resource"
    app = res / "AppleMain"
    db = res / DB
    spec = root / "spec"
    for p in (app, db, spec / "engine", spec / "Resource/Common/Database"):
        p.mkdir(parents=True)
    (spec / SPECS[0]).write_text("synthetic\n")
    (spec / SPECS[1]).write_bytes(manifest_json({"build_sha256": BUILD, "identified_calls": 490}))
    (spec / SPECS[2]).write_text("{}\n")
    (db / "DBList.xml").write_text(
        '<allm><DatabaseList><D type="resource" '
        'value="/Database/DropRuleInfos.xml"/></DatabaseList></allm>'
    )
    shutil.copyfile(db / "DBList.xml", spec / SPECS[3])
    (db / "DropRuleInfos.xml").write_text("<FakeLootLogic/>")
    (app / GPU_TABLE).write_bytes(
        (
            "\ufeff<allm>\r\n"
            '<PerformanceStateReferenceTable type="PerformanceStateReferenceTable">\r\n'
            '<Nvidia type="associative_array">\r\n</Nvidia>\r\n'
            '<AMD type="associative_array">\r\n</AMD>\r\n'
            '<Etc type="associative_array" />\r\n</PerformanceStateReferenceTable>\r\n</allm>\r\n'
        ).encode("utf-16le")
    )
    for p in GPU_PRESETS:
        (app / p).write_bytes(
            b"\xef\xbb\xbf<allm>\r\n<Option>\r\n"
            b' <ForegroundMaxFrameRate type="float" value="100" />\r\n'
            b' <BackgroundMaxFrameRate type="float" value="20" />\r\n</Option>\r\n</allm>\r\n'
        )

    (db / FONT).write_bytes(
        (
            '\ufeff[FontConfig "ko-KR"]\r\nfontlib "fonts_kr.swf"\r\n'
            'tr "repeat" = "Korean"\r\ntr "unique" = "Korean-only"\r\n'
            'tr "ambiguous" = "keep next fallback"\r\n'
        ).encode()
    )
    (db / ZH_FONT).write_bytes(
        (
            '\ufeff[FontConfig "zh-Hans"]\r\nfontlib "fonts_ch.swf"\r\n'
            'tr "repeat" = "Chinese"\r\ntr "ambiguous" = "not sure "quoted""\r\n'
        ).encode()
    )

    (db / "GlobalPreloading.xml").write_bytes(
        b'<allm>\r\n<GlobalPreloadList type="array">\r\n'
        b'<!-- <item type="resource" value="/Map/Nope" /> -->\r\n'
        b' <item type="resource" value="/Map/A.xml" />\r\n'
        b' <item type="resource" value="/Map/A.xml" />\r\n</GlobalPreloadList>\r\n</allm>\r\n'
    )
    cond = (
        '<item type="Apple::Sdb::MapRenderTimeInfo::Condition"><MapPath type="resource" '
        'value="/Map/A"/><EndTime value="12"/></item>'
    )
    (db / "MapRenderTimeInfo.xml").write_bytes(
        (
            "\ufeff<allm>\r\n<MapRenderTimeInfo>\r\n"
            "<ConditionInfos>" + cond + cond + cond.replace('"12"', '"13"') + "</ConditionInfos>\r\n"
            "<ConditionInfos>" + cond + "</ConditionInfos>\r\n</MapRenderTimeInfo>\r\n</allm>\r\n"
        ).encode("utf-16le")
    )
    return res, app, db, spec


def self_test():
    with tempfile.TemporaryDirectory(prefix="kritika-p4-fixture-") as folder:
        root = Path(folder)
        res, app, db, spec = write_overlay_test_inputs(root)
        graph = {
            "reference_score": 5501,
            "vendors": {
                "Nvidia": ["geforce rtx 5060 ti"],
                "AMD": ["radeon rx 9060"],
                "Etc": ["intel arc b580 graphics"],
            },
        }
        output = root / "fast_overlay"
        initial = {p: digest(p) for p in res.rglob("*") if p.is_file()}
        x, tag = build(res, spec, output, models=graph)
        old_files = {p.relative_to(output): digest(p) for p in output.rglob("*") if p.is_file()}
        assert tag == "published" and x["trim_count"] == 0 and "font" in x["preloading"]
        assert not (output / "Database/DropRuleInfos.xml").exists()
        same, tag = build(res, spec, output, models=graph)
        assert tag == "unchanged" and initial == {p: digest(p) for p in initial} and same == x
        y, tag = build(res, spec, output, "zh-Hans", True, models=graph)
        assert tag == "published" and y["preloading"]["font"]["removed"] == 1
        f = (output / "Database" / FONT).read_bytes()
        assert b'"repeat"' not in f and b'"unique"' in f and b'"ambiguous"' in f
        assert (output / "Database" / ZH_FONT).read_bytes() == (db / ZH_FONT).read_bytes()
        assert y["preloading"]["GlobalPreloading.xml"]["exact_duplicates_removed"] == 1
        assert (
            y["preloading"]["MapRenderTimeInfo.xml"]["exact_duplicates_removed_same_condition_scope"] == 1
        )
        assert xml(output / "DefaultHigh.xml").find("Option/ForegroundMaxFrameRate").get("value") == "144"
        assert x == rollback(output)
        assert old_files == {p.relative_to(output): digest(p) for p in output.rglob("*") if p.is_file()}
        assert initial == {p: digest(p) for p in initial}
        with TestCase().assertRaisesRegex(ValueError, "output and all source trees must be disjoint"):
            build(res, spec, app / "nope", models=graph)
        (output / "DefaultHigh.xml").write_text("synthetic corruption")
        with TestCase().assertRaisesRegex(ValueError, r"overlay bytes changed: DefaultHigh\.xml"):
            verify(output)
        assert not output.with_name(output.name + ".build.lock").exists()
    return {
        "self_test": True,
        "checks": "GPU groups, UTF-16LE/CRLF, native frame settings, "
        "DB keep rules, locale dedup, exact schedule scope, idempotence, rollback, tamper refusal",
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--resource-root", type=Path)
    parser.add_argument("--spec-root", type=Path)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--locale", choices=("zh-Hans",))
    parser.add_argument("--font-companion", choices=("copy", "hardlink"), default="copy")
    parser.add_argument("--asset-index", type=Path)
    parser.add_argument(
        "--trim-drop-rules",
        action="store_true",
        help="Emit verified client-only empty DropRuleInfos.xml shell (server still reads Resource)",
    )
    parser.add_argument("--self-test", action="store_true")
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--verify", action="store_true")
    group.add_argument("--rollback", action="store_true")
    args = parser.parse_args()
    if args.self_test:
        print(json.dumps(self_test()))
        return
    require(args.output is not None, "supply --output")
    if args.rollback or args.verify:
        x = rollback(args.output) if args.rollback else verify(args.output)
        operation = "rolled-back" if args.rollback else "verified"
    else:
        require(args.resource_root, "supply --resource-root")
        require(
            args.font_companion != "hardlink" or args.locale == "zh-Hans",
            "hardlink only applies to the confirmed zh-Hans companion",
        )
        x, operation = build(
            args.resource_root,
            args.spec_root,
            args.output,
            args.locale,
            args.font_companion == "hardlink",
            index_paths(args.asset_index),
            trim_drop_rules=args.trim_drop_rules,
        )
    print(
        json.dumps(
            {
                "operation": operation,
                "files": len(x["files"]),
                "gpu_table": x["gpu_table"],
                "preloading": x["preloading"],
                "trim_count": x["trim_count"],
                "estimated_parse_input_bytes_avoided": x["estimated_parse_input_bytes_avoided"],
            },
            ensure_ascii=False,
            indent=2,
        )
    )


if __name__ == "__main__":
    try:
        main()
    except (ValueError, TypeError, KeyError, OSError, ET.ParseError) as exc:
        raise SystemExit(f"overlay refused: {exc}") from None
