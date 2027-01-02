# 【职责】通过实际单文件和批量入口验证自有 SBF4 的字节持久化。
# 【上下游】只创建测试 XML，读取发布文件与独立结构回执；不读取或再分发商业内容。
# 【不变量】不能表示的数不发表，也不能盖掉历史输出。
# 【修改指南】数值变化同时比规范写法的完整字节、独立数值及原子失败。
from pathlib import Path
from concurrent.futures import ProcessPoolExecutor
from hashlib import sha256
import json
import os
from unittest.mock import patch
import struct
import subprocess
import sys
import tempfile

COMPILER = Path(__file__).resolve().parents[2] / "kritika_test/tools/compile_sbf4.py"
SAMPLE = b"""<root><entry type="Apple::Sdb::ActionInfo::State">
<Id type="wstring" value="Walk_Narrow"/><FixedZoom type="wstring" value="true"/>
</entry><AnimationPath/><MeshPaths><item type="resource" value="old.mesh"/></MeshPaths></root>"""


def cli(*args, success=True):
    run = subprocess.run([sys.executable, COMPILER, *args], capture_output=True)
    assert (run.returncode == 0) == success, (run.stdout, run.stderr)


def exact_scientific_integers(root):
    raw = root / "exact.xml"
    out = root / "exact.bin"
    form = "<x><v type='{}' value='{}'/></x>"
    for kind, spelling, canonical, fmt in (
        ("int", "25e1", "250", "i"), ("int64", "-.25E2F", "-25", "q"),
        ("uint64", "184467440737095516150E-1", "18446744073709551615", "Q"),
        ("int64", "-922337203685477580800e-2", "-9223372036854775808", "q"),
    ):
        raw.write_text(form.format(kind, canonical), encoding="ascii")
        cli(raw, out)
        ordinary = out.read_bytes()
        raw.write_text(form.format(kind, spelling), encoding="ascii")
        cli(raw, out)
        assert out.read_bytes() == ordinary and struct.unpack_from("<" + fmt, ordinary, 8) == (int(canonical),)
    original = out.read_bytes()
    for kind, bad in (("int", "3e-2"), ("uint16", "65536e0"), ("uint64", "-1e0"),
                      ("int64", "1e99999999"), ("int64", "1e-99999999"), ("int", "1e2?")):
        raw.write_text(form.format(kind, bad), encoding="ascii")
        cli(raw, out, success=False)
        assert out.read_bytes() == original
    raw.write_text(form.format("int64", "9223372036854775808"), encoding="ascii")
    verifier = COMPILER.with_name("sbf4_roundtrip_verify.py")
    check = subprocess.run([sys.executable, verifier, raw, out], capture_output=True)
    assert check.returncode == 1 and b"Traceback" not in check.stderr
    assert b"source number outside int64 range at byte 8" in check.stderr
    assert out.read_bytes() == original


def verify(root):
    data = root / "db"
    action = data / "aCTioN" / "sample.XML"
    action.parent.mkdir(parents=True)
    action.write_bytes(SAMPLE)
    single = root / "one.bin"
    overlay = root / "batch"
    cli(action, single)
    cli("--batch", "--jobs", "1", data, overlay)
    out = single.read_bytes()
    assert out == (overlay / "aCTioN/sample.XML").read_bytes()
    assert struct.unpack_from("<I", out)[0] == 0x000FE126
    assert b"Walk_Narrow\0" in out and "true".encode("utf-16-le") not in out
    assert b"old.mesh" not in out and "old.mesh".encode("utf-16-le") not in out
    cli(action, action, success=False)
    assert action.read_bytes() == SAMPLE
    cli("--batch", data, data / "overlay", success=False)
    action.write_bytes(b"<unclosed>")
    cli(action, single, success=False)
    cli("--batch", data, overlay, success=False)
    assert single.read_bytes() == out and not list(root.rglob(".sbf4-*"))
    action.unlink()
    edge = data / "Stage" / "edge.xml"
    edge.parent.mkdir()
    edge.write_bytes(
        b'<allm><CollisionShape type="Apple::CollisionShape"><Radius type="float" value="0.5"/></CollisionShape>'
        b'<item type="Apple::Sdb::StageInfo"><RecommandMemberNumber type="int" value="4"/>'
        b'<SectorCenterPosition type="bool" value="(1.5,2.5,3.5)"/></item></allm>'
    )
    edge_bin = root / "edge.bin"
    cli(edge, edge_bin)
    eb = edge_bin.read_bytes()
    assert struct.pack("<fff", 1.5, 2.5, 3.5) in eb
    assert eb.count(struct.pack("<II", 497939, 2)) == 1
    edge.unlink()
    known = data / "DBList.xml"
    known.write_bytes(b" " * 32768 + b"<root/>")
    cli("--batch", data, overlay)
    stale = overlay / "DBList.xml"
    assert not stale.exists()
    stale.write_bytes(b"prior")
    cli("--batch", data, overlay, success=False)
    assert stale.read_bytes() == b"prior"


def rejected_bytes_do_not_change_after_worker_returns(root):
    # Use a real worker and actual NTFS source; select the instant between delivery and parent receipt assembly.
    sys.path.insert(0, str(COMPILER.parent))
    import compile_sbf4 as compiler

    source = root / "revision-inputs"
    source.mkdir()
    xml = source / "change.xml"
    old = b"<root><wrong></root>"
    replacement = b"<root><good/></root>"
    assert len(old) == len(replacement)
    xml.write_bytes(old)
    bad_receipt = root / "rejected.json"
    overlay = root / "revision-overlay"
    raw_submit = ProcessPoolExecutor.submit

    def publish_revision(pool, *args, **kwargs):
        future = raw_submit(pool, *args, **kwargs)
        read_result = future.result

        def deliver(*result_args, **result_kwargs):
            records = read_result(*result_args, **result_kwargs)
            assert all(record["status"] == "failed" for record in records)
            xml.write_bytes(replacement)
            return records

        future.result = deliver
        return future

    with patch.object(ProcessPoolExecutor, "submit", publish_revision):
        assert compiler.run_batch(source, overlay, 2, complete=True, receipt=bad_receipt) == 1
    row = json.loads(bad_receipt.read_bytes())["entries"][0]
    assert not overlay.exists() and row["status"] == "failed" and row["xml_parser_location"]
    assert row["source_sha256"] == sha256(old).hexdigest(), "failure was attributed to the later XML revision"
    assert row["source_bytes"] == len(old) and xml.read_bytes() == replacement
    good_receipt = root / "corrected.json"
    cli("--batch", "--all-xml", "--jobs", "1", "--receipt", good_receipt, source, overlay)
    row = json.loads(good_receipt.read_bytes())["entries"][0]
    assert row["status"] == "persisted_readback" and row["source_sha256"] == sha256(replacement).hexdigest()
    absent = compiler.plain_receipt(source / "DBList.xml", source)
    assert absent["status"] == "failed" and absent["source_read_error"] == "FileNotFoundError"
    assert "source_sha256" not in absent and "source_bytes" not in absent


def bounded_work_queue(root):
    sys.path.insert(0, str(COMPILER.parent))
    import compile_sbf4 as compiler

    source = root / "bounded-inputs"
    source.mkdir()
    output = root / "bounded-output"
    raw_submit = ProcessPoolExecutor.submit
    pending = peak = 0

    def watched(pool, *args, **kwargs):
        nonlocal pending, peak
        future = raw_submit(pool, *args, **kwargs)
        pending += 1
        peak = max(peak, pending)
        read_result = future.result

        def consume(*result_args, **result_kwargs):
            nonlocal pending
            pending -= 1
            return read_result(*result_args, **result_kwargs)

        future.result = consume
        return future

    for index in range(17):
        (source / f"owned{index:02}.xml").write_bytes(b"<r><v type='int' value='7'/></r>")
    with patch.object(ProcessPoolExecutor, "submit", watched):
        assert compiler.run_batch(source, output, 2, complete=True) == 0
    assert pending == 0
    assert 0 < peak <= 4, f"unconsumed process chunks grew with the entire source tree: peak={peak}"
    assert len(list(output.glob("*.xml"))) == 17
    compile_peak = peak
    from sbf4_audit import audit

    pending = peak = 0
    with patch.object(ProcessPoolExecutor, "submit", watched):
        report = audit(source, 2)
    assert pending == 0 and 0 < peak <= 4, f"unconsumed audit chunks: {peak}"
    assert report["input_count"] == 17 and report["totals"] == {"verified": 17}
    assert [entry["path"] for entry in report["entries"]] == [f"owned{i:02}.xml" for i in range(17)]
    empty = root / "empty-audit"
    empty.mkdir()
    empty_report = audit(empty, 2)
    assert empty_report["input_count"] == 0 and empty_report["entries"] == []
    for entry in report["entries"]:
        assert sha256((output / entry["path"]).read_bytes()).hexdigest() == entry["binary_sha256"]
    print(f"actual bounded pool: 17 files, compile peak={compile_peak}, audit peak={peak}")


def native_change_hp_string_types(root):
    source, target = root / "change-hp.xml", root / "change-hp.sbf"
    entry = (b'<item type="pair"><key type="wstring" value="buffId"/>'
             b'<value type="float" value="Fixture_Buff"/></item>')
    header = (b'<allm version="(0,0)"><ChangeHpInfo type="array">'
              b'<item type="Apple::Sdb::ChangeHpInfo"><StringParams type="associative_array">')
    footer = b'</StringParams></item></ChangeHpInfo></allm>'
    authored = header + entry + footer
    source.write_bytes(authored)
    cli(source, target)
    expected = target.read_bytes()
    source.write_bytes(authored.replace(b'<value type="float"', b'<value type="wstring"'))
    cli(source, target)
    assert target.read_bytes() == expected
    for alternative in (
        authored.replace(b'buffId', b'elementalAttributeType'),
        authored.replace(b'StringParams', b'NumberParams'),
        authored.replace(b'::ChangeHpInfo"', b'::Other"'),
        authored.replace(b'(0,0)', b'(2,0)'),
        header + entry.removeprefix(b'<item type="pair">').removesuffix(b'</item>') + footer,
        authored.replace(b'Fixture_Buff', b'5.5.5'),
    ):
        source.write_bytes(alternative)
        cli(source, target, success=False)
        assert target.read_bytes() == expected and source.read_bytes() == alternative


def native_power_chaos_ids(root):
    sys.path.insert(0, str(COMPILER.parent))
    from collections import Counter
    import xml.etree.ElementTree as ET
    from compile_sbf4 import compile_xml_bytes
    from sbf4_roundtrip_verify import verify_bytes
    import sbf4_native_catalog_keys as catalog

    record = ('<item type="Apple::Sdb::PowerOfChaosInfo::RandomStatusInfo">'
              '<Id type="int" value="Fixture_Status_{0}"/><IncreaseType type="wstring" value="ADD"/>'
              '<Range type="associative_array"/></item>')
    groups = []
    for key in range(1, 6):
        rows = ''.join(record.format(key * 8 + number) for number in range(8))
        groups.append(f'<item type="pair"><key type="int" value="{key}"/>'
                      f'<value type="array">{rows}</value></item>')
    raw = ('<allm version="(0,0)"><PowerOfChaosInfo type="Apple::Sdb::PowerOfChaosInfo">'
           '<RandomCubeStatus type="associative_array">' + ''.join(groups)
           + '</RandomCubeStatus></PowerOfChaosInfo></allm>').encode("utf-8")
    source, target = root / "power-status.xml", root / "power-status.sbf"
    source.write_bytes(raw)
    cli(source, target, success=False)
    assert not target.exists() and source.read_bytes() == raw
    counts = Counter()
    tree = ET.fromstring(raw)
    with patch.object(catalog, "POWER_CHAOS_SOURCE", sha256(raw).hexdigest()):
        catalog.restore_native_power_chaos_ids(tree, raw, counts)
        binary = compile_xml_bytes(raw)
        verify_bytes(raw, binary, is_action=False)
    assert counts == {"native_power_chaos_random_status_id_utf16": 40}
    explicit = raw.replace(b'<Id type="int"', b'<Id type="wstring"')
    assert compile_xml_bytes(explicit) == binary
    assert source.read_bytes() == raw
    changed = raw.replace(b"RandomCubeStatus", b"DifferentStatus")
    with patch.object(catalog, "POWER_CHAOS_SOURCE", sha256(changed).hexdigest()):
        try:
            compile_xml_bytes(changed)
        except ValueError as failure:
            assert "Proven PowerOfChaosInfo owner shape changed" in str(failure)
        else:
            raise AssertionError("a different owner path accepted the native field evidence")


def native_belt_link_descriptions(root):
    sys.path.insert(0, str(COMPILER.parent))
    from collections import Counter
    import xml.etree.ElementTree as ET
    from compile_sbf4 import compile_xml_bytes
    from sbf4_roundtrip_verify import verify_bytes
    import sbf4_native_catalog_keys as catalog

    pairs = "".join(
        f'<item type="pair"><key type="wstring" value="OWN_{number}"/>'
        f'<value type="float" value="Belt.Link.OWN_{number}.Desc"/></item>'
        for number in range(34)
    )
    raw = ('<allm version="(0,0)"><BeltInfo type="Apple::Sdb::BeltInfo">'
           '<LinkDescs type="associative_array">' + pairs + '</LinkDescs></BeltInfo></allm>').encode("utf-8")
    source, target = root / "belt.xml", root / "belt.sbf"
    source.write_bytes(raw)
    cli(source, target, success=False)
    assert not target.exists() and source.read_bytes() == raw
    counts = Counter()
    tree = ET.fromstring(raw)
    with patch.object(catalog, "BELT_SOURCE", sha256(raw).hexdigest()):
        catalog.restore_native_belt_link_descriptions(tree, raw, counts)
        binary = compile_xml_bytes(raw)
        verify_bytes(raw, binary, is_action=False)
    assert counts == {"native_belt_link_description_utf16": 34}
    assert compile_xml_bytes(raw.replace(b'<value type="float"', b'<value type="wstring"')) == binary
    changed = raw.replace(b"Belt.Link.OWN_0.Desc", b"Belt.Link.OTHER.Desc")
    with patch.object(catalog, "BELT_SOURCE", sha256(changed).hexdigest()):
        try:
            compile_xml_bytes(changed)
        except ValueError as failure:
            assert "Proven BeltInfo LinkDescs literal changed" in str(failure)
        else:
            raise AssertionError("different authored description accepted as the proven string")
    assert source.read_bytes() == raw


def hot_overlay_keeps_declared_output_root(root):
    source = root / "redirect-src"
    overlay = root / "redirect-overlay"
    original = root / "independent-payload"
    moved = overlay / "Action"
    for folder in (source / "Action", overlay, original):
        folder.mkdir(parents=True)
    xml = source / "Action" / "sample.xml"
    xml.write_bytes(b"<r><v type='int' value='2'/></r>")
    sentinel = original / xml.name
    untouched = b"<r><v type='int' value='9'/></r>"
    sentinel.write_bytes(untouched)
    if os.name == "nt":
        result = subprocess.run(
            ["cmd.exe", "/d", "/c", "mklink", "/J", str(moved), str(original)],
            capture_output=True,
        )
        assert result.returncode == 0, result.stderr
    else:
        moved.symlink_to(original, target_is_directory=True)
    try:
        result = subprocess.run([sys.executable, COMPILER, "--batch", "--jobs", "1", source, overlay],
                                capture_output=True)
        assert sentinel.read_bytes() == untouched, "hot overlay replaced independent fixture"
        assert result.returncode != 0 and b"batch output path is redirected" in result.stderr
    finally:
        if os.name == "nt":
            moved.rmdir()
        else:
            moved.unlink()
    cli("--batch", "--jobs", "1", source, overlay)
    assert (moved / xml.name).is_file() and sentinel.read_bytes() == untouched


def receipt_io_failure_rolls_back(root):
    sys.path.insert(0, str(COMPILER.parent))
    from compile_sbf4 import run_batch

    source, output, receipt = root / "io-input", root / "io-overlay", root / "io.json"
    source.mkdir()
    sample = source / "sample.xml"
    raw = b"<root><v type='int' value='2'/></root>"
    sample.write_bytes(raw)
    with patch.object(os, "link", side_effect=OSError("isolated manifest I/O failure")):
        try:
            run_batch(source, output, 1, True, receipt)
        except OSError as error:
            assert str(error) == "isolated manifest I/O failure"
        else:
            raise AssertionError("expected receipt failure")
    assert not output.exists(), "receipt failure left an unreceipted overlay"
    assert not receipt.exists()
    assert sample.read_bytes() == raw
    print("SBF4 receipt I/O failure rolls back only its verified overlay")


def published_receipt_cleanup_failure(root):
    sys.path.insert(0, str(COMPILER.parent))
    from compile_sbf4 import run_batch

    source, output, receipt = root / "cleanup-input", root / "cleanup-overlay", root / "cleanup.json"
    source.mkdir()
    (source / "sample.xml").write_bytes(b"<root><v type='int' value='1'/></root>")
    original = Path.unlink

    def unlink(path, *args, **kwargs):
        if path.name.startswith(".proof-"):
            raise OSError("isolated post-publication cleanup fault")
        return original(path, *args, **kwargs)

    with patch.object(Path, "unlink", unlink):
        assert run_batch(source, output, 1, True, receipt) == 0
    assert (output / "sample.xml").is_file()
    assert json.loads(receipt.read_bytes())["published_complete_overlay"]
    print("SBF4 published receipt survives its unrelated staging cleanup fault")


def native_np_gauge_type_scope(root):
    raw = (b'<allm version="(0,0)"><Id type="wstring" value="F_SCYTHE_00"/>'
           b'<Actions type="array"><item type="Apple::Sdb::ActionInfo">'
           b'<Id type="wstring" value="Revive"/>'
           b'<NPActionInfo type="Apple::Sdb::ActionInfo::NPInfo">'
           b'<AddValue type="uint32" value="100"/>'
           b'<AddValueOnPvp type="uint32" value="30"/>'
           b'<GaugeChangeTime type="uint32" value="0.1"/>'
           b'</NPActionInfo></item></Actions></allm>')
    source = root / "gauge-scope.xml"
    target = root / "gauge-scope.bin"
    source.write_bytes(raw.replace(b'GaugeChangeTime type="uint32"', b'GaugeChangeTime type="float"'))
    cli(source, target)
    reference = target.read_bytes()
    source.write_bytes(raw)
    result = subprocess.run([sys.executable, COMPILER, source, target], capture_output=True)
    assert result.returncode != 0 and b"integer_truncated_or_wrapped" in result.stderr
    assert target.read_bytes() == reference
    print("SBF4 native NP gauge lookalikes remain strict")


if __name__ == "__main__":
    if sys.argv[1:] == ["--receipt-io-failure"]:
        with tempfile.TemporaryDirectory() as tmp:
            receipt_io_failure_rolls_back(Path(tmp))
        raise SystemExit(0)
    if sys.argv[1:] == ["--receipt-cleanup"]:
        with tempfile.TemporaryDirectory() as tmp:
            published_receipt_cleanup_failure(Path(tmp))
        raise SystemExit(0)
    if sys.argv[1:] == ["--bounded-work-queue"]:
        with tempfile.TemporaryDirectory() as tmp:
            bounded_work_queue(Path(tmp))
        raise SystemExit(0)
    if sys.argv[1:] == ["--hot-overlay-boundary"]:
        with tempfile.TemporaryDirectory() as tmp:
            hot_overlay_keeps_declared_output_root(Path(tmp))
        raise SystemExit(0)
    if sys.argv[1:] == ["--native-belt-link"]:
        with tempfile.TemporaryDirectory() as tmp:
            native_belt_link_descriptions(Path(tmp))
        raise SystemExit(0)
    if sys.argv[1:] == ["--native-power-chaos"]:
        with tempfile.TemporaryDirectory() as tmp:
            native_power_chaos_ids(Path(tmp))
        raise SystemExit(0)
    if sys.argv[1:] == ["--native-change-hp"]:
        with tempfile.TemporaryDirectory() as tmp:
            native_change_hp_string_types(Path(tmp))
        raise SystemExit(0)
    with tempfile.TemporaryDirectory() as tmp:
        receipt_io_failure_rolls_back(Path(tmp))
        published_receipt_cleanup_failure(Path(tmp))
        native_change_hp_string_types(Path(tmp))
        native_power_chaos_ids(Path(tmp))
        native_belt_link_descriptions(Path(tmp))
        native_np_gauge_type_scope(Path(tmp))
        exact_scientific_integers(Path(tmp))
        verify(Path(tmp))
        rejected_bytes_do_not_change_after_worker_returns(Path(tmp))
        bounded_work_queue(Path(tmp))
        hot_overlay_keeps_declared_output_root(Path(tmp))
        from sbf4_alias_boundaries import verify_aliases
        verify_aliases(Path(tmp))
    print("SBF4 rejected revision and corrected persisted readback are bound to their own actual bytes")
    print("SBF4: single=batch; narrow string; action override; legacy mesh; atomic failure; plain XML guards OK")
