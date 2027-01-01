# 【模块职责】用自造 XML 见证 SBF4 字节回读、索引边界及批处理原子发布。
# 【上游入口与下游输出】单独运行本文件；仅用系统临时目录，不读取用户私有配置。
# 【线程模型与不变量】修改副本的载荷不影响原文件；每个坏样本必须失败。
# 【安全修改指南】别改坏样本来绕过回读；分别保留字节相等与错误拒绝断言。
from pathlib import Path
from unittest.mock import patch
import json
import struct
import subprocess
import sys
import tempfile

TOOLS = Path(__file__).resolve().parents[2] / "kritika_test/tools"
sys.path.insert(0, str(TOOLS))
from compile_sbf4 import compile_job, compile_xml_bytes
from sbf4_roundtrip_verify import InvalidSbf4, main as verify_main, verify_bytes, verify_tree

ACTION = b"""<allm><Action type="Apple::Sdb::ActionInfo::State">
  <Id type="wstring" value="Walk_Narrow"/><Params type="associative_array">
    <item type="pair"><key type="string" value="Speed"/><value type="string" value="At1"/></item>
  </Params>
</Action><Shape type="Apple::CollisionShape"><Radius type="float" value="0.5"/></Shape>
<MeshPaths><item type="resource" value="old.mesh"/></MeshPaths></allm>"""


def check_matching_bom_blocks():
    # Put one supplementary character on both sides of a real parser-feed boundary.
    for bom, codec, declared in ((b"\xef\xbb\xbf", "utf-8", "utf-8"),
                                 (b"\xff\xfe", "utf-16-le", "utf-16"),
                                 (b"\xfe\xff", "utf-16-be", "utf-16")):
        prolog = f'<?xml version="1.0" encoding="{declared}"?>'
        opening = '<allm><Label type="wstring" value="'
        unit = len("x".encode(codec))
        padding = (128 * 1024 - len(bom + (prolog + opening).encode(codec))) // unit - 1
        value = "x" * padding + "🙂汉"
        body = opening + value + '&amp;end"/></allm>'
        raw = bom + (prolog + body).encode(codec)
        start = raw.index("🙂".encode(codec))
        assert start < 128 * 1024 < start + len("🙂".encode(codec))
        binary = compile_xml_bytes(raw)
        assert binary == compile_xml_bytes(body.encode("utf-8"))
        verify_bytes(raw, binary, is_action=False)

    # A physical UTF-16 source with an old UTF-8 label must retain its original meaning.
    body = '<allm><Label type="wstring" value="云"/></allm>'
    stale = ('<?xml version="1.0" encoding="utf-8"?>' + body).encode("utf-16")
    assert compile_xml_bytes(stale) == compile_xml_bytes(body.encode("utf-8"))


def expect_invalid(xml: bytes, binary: bytes, label: str):
    try:
        verify_bytes(xml, binary, is_action=True)
    except InvalidSbf4:
        return
    raise AssertionError(label)


def check_corruption():
    binary = compile_xml_bytes(ACTION, is_action=True)
    verify_bytes(ACTION, binary, is_action=True)
    assert b"Walk_Narrow\0" in binary and "Walk_Narrow".encode("utf-16-le") not in binary
    assert b"Speed\0" in binary and b"At1\0" in binary
    bad = bytearray(binary)
    bad[bad.index(b"Walk_Narrow\0") + len(b"Walk_Narrow")] = 7
    expect_invalid(ACTION, bytes(bad), "accepted a damaged narrow terminator")
    bad = bytearray(binary)
    (index,) = struct.unpack_from("<I", bad, 4)
    struct.pack_into("<I", bad, index + 16, len(binary))
    expect_invalid(ACTION, bytes(bad), "accepted an index offset past the payload")
    expect_invalid(ACTION, binary + b"\0", "accepted an unindexed byte")
    expect_invalid(ACTION.replace(b"0.5", b"0.25"), binary, "accepted altered source")
    expect_invalid(b"<x><v type='float' value='nan'/></x>",
        compile_xml_bytes(b"<x><v type='float' value='nan'/></x>"), "accepted a nonfinite scalar")


def check_signed_zero_and_repeated_fields():
    xml = b"<x><v type='double' value='-0.0'/><v type='double' value='0.0'/></x>"
    binary = compile_xml_bytes(xml, is_action=True)
    verify_bytes(xml, binary, is_action=True)
    # Sibling groups restart their local occurrence counters, even below different parents.
    first = b"<Group><v type='uint16' value='17'/></Group>"
    second = first.replace(b"17", b"83")
    branches = b"<root>" + first + b"<Wrapper>" + second + b"</Wrapper>" + second + b"</root>"
    verify_bytes(branches, compile_xml_bytes(branches), is_action=False)
    expect_invalid(xml.replace(b"-0.0", b"0.0"), binary, "accepted wrong zero sign")
    expect_invalid(xml.replace(b"-0.0", b"-1.0"), binary, "accepted wrong first repeated value")
    expect_invalid(xml.replace(b"value='0.0'", b"value='1.0'"), binary, "accepted wrong last repeated value")
    # Radius is intentionally indexed twice by the action collision-shape contract.
    action = compile_xml_bytes(ACTION, is_action=True)
    expect_invalid(ACTION.replace(b"Radius", b"Other"), action, "accepted wrong mirrored field")


def full_cli(source: Path, output: Path):
    return subprocess.run(
        [sys.executable, str(TOOLS / "compile_sbf4.py"), "--batch", "--all-xml", "--jobs", "1", source, output],
        capture_output=True, check=False,
    )


def check_batch(work: Path):
    source, output = work / "source", work / "overlay"
    source.mkdir()
    small = source / "small.xml"
    small.write_bytes(b"<x><v type='uint16' value='007'/></x>")
    manifests = ("StageList.xml", "ItemList.XML", "qUeStLiSt.xml")
    for manifest in manifests:
        (source / manifest).write_bytes(b"<allm><Paths/></allm>")
    damaged = source / "bad.xml"
    damaged.write_bytes(b"<x")
    assert full_cli(source, output).returncode == 1
    assert not output.exists()
    damaged.unlink()
    run = full_cli(source, output)
    assert run.returncode == 0, (run.stdout, run.stderr)
    assert not any((output / name).exists() for name in manifests)
    report = verify_tree(source, output)
    assert (report["verified"], report["plain_xml"], report["errors"]) == (1, len(manifests), [])
    destination = work / "proof.json"
    with patch.object(sys, "argv", ["verify", str(source), str(output), "--report", str(destination)]):
        with patch("os.fsync", side_effect=OSError("simulated disk flush failure")):
            assert verify_main() == 1 and not destination.exists()
        assert verify_main() == 0 and json.loads(destination.read_text("utf8")) == report
        saved = destination.read_bytes()
        assert verify_main() == 1 and destination.read_bytes() == saved
    assert full_cli(source, output).returncode == 1


def catalog_scoped_action(root):
    # The same declared value has two different, known wire widths in these two catalog families.
    xml = b'<root><FixedZoom type="uint32" value="1"/></root>'
    neutral, nested = (root / name / "copy" / "Common" / "Database" for name in ("neutral", "Action"))
    files = {"Item/visible.xml": 4, "Item/Action/visible.xml": 4, "aCtIoN/visible.xml": 1}
    results = {}
    for source in (neutral, nested):
        overlay = source.parents[2] / "owned-overlay"
        for name in files:
            file = source / name
            file.parent.mkdir(parents=True, exist_ok=True)
            file.write_bytes(xml)
        run = full_cli(source, overlay)
        assert run.returncode == 0, (run.stdout, run.stderr)
        report = verify_tree(source, overlay)
        assert report["verified"] == len(files) and not report["errors"]
        widths = {}
        for name, expected in files.items():
            wire = (overlay / name).read_bytes()
            start = struct.unpack_from("<I", wire, 4)[0]
            widths[name] = start - 8
            assert wire[8:start] == (1).to_bytes(widths[name], "little")
            direct = overlay.parent / ("single-" + name.replace("/", "-"))
            record = compile_job((source / name, direct))
            assert record["status"] == "persisted_readback" and direct.read_bytes() == wire
        results[str(source)] = widths
        print("OWNED_SCHEMA_ROOT", source, widths, flush=True)
    assert all(widths == files for widths in results.values()), results


def catalog_action_subtrees(root):
    catalog = root / "Action" / "work" / "Common" / "Database"
    leaves = {"Action/Motions": 1, "Item/Action": 4, "Item/Views": 4}
    xml = b'<root><FixedZoom type="uint32" value="1"/></root>'
    for path in leaves:
        folder = catalog / path
        folder.mkdir(parents=True)
        (folder / "field.xml").write_bytes(xml)
    full = root / "whole"
    run = full_cli(catalog, full)
    assert run.returncode == 0, (run.stdout, run.stderr)
    observed = {}
    for index, (name, expected) in enumerate(leaves.items()):
        for depth, subtree in (("family", (catalog / name).parent), ("leaf", catalog / name)):
            partial = root / (str(index) + "-" + depth)
            run = full_cli(subtree, partial)
            assert run.returncode == 0, (run.stdout, run.stderr)
            member = (catalog / name / "field.xml").relative_to(subtree)
            published = (partial / member).read_bytes()
            whole = (full / name / "field.xml").read_bytes()
            independent = struct.unpack_from("<I", published, 4)[0] - 8
            observed[(name, depth)] = (independent, published == whole)
        assert len(verify_tree(catalog / name, root / (str(index) + "-leaf"))["errors"]) == 0
    print("SCOPED_XML_SCHEMA", observed, flush=True)
    assert all(observed[(name, depth)] == (width, True)
               for name, width in leaves.items() for depth in ("family", "leaf")), observed


def pair_document(kind, value):
    return (f'<allm><Owner type="pair"><key type="{kind}" value="{value}"/>'
            '<value type="wstring" value="fixture"/></Owner></allm>').encode("utf-8")


def check_declared_pair_numbers(root):
    from collections import Counter

    cases = [("int", "2e+1", "20"), ("int32", ".0", "0"), ("int", "10.f", "10"),
             ("uint32", "8U", "8"), ("uint32", "10.E+2", "1000"), ("uint32", "0u", "0")]
    for kind, text, number in cases:
        sample = pair_document(kind, text)
        binary = compile_xml_bytes(sample)
        assert binary == compile_xml_bytes(pair_document(kind, number)), (kind, text)
        review = Counter()
        verify_bytes(sample, binary, is_action=False, source_review=review)
        assert not review
    for symbol in ("Belt.Link.HIGH", "Rune_1e3", "ITEM_2U", "0hero"):
        actual = compile_xml_bytes(pair_document("int", symbol))
        assert actual == compile_xml_bytes(pair_document("wstring", symbol))
    source = root / "pair.xml"
    target = root / "pair.bin"
    for kind, text in (("int", "2e-1"), ("uint32", "4294967296U"), ("int32", "9e32")):
        source.write_bytes(pair_document(kind, text))
        assert compile_job((source, target))["status"] == "failed"
        assert not target.exists()
    print("Declared integer pairs: six exact wire values, four symbolic labels and three refused values")


def check_complete_vector_terminators(root: Path):
    from collections import Counter

    fields = [("int2", "-17, 19", "ii", (-17, 19)), ("float2", "1.25,-0", "ff", (1.25, -0.0)),
              ("float3", "0.1,0.1,0.1", "fff", (0.1, 0.1, 0.1)),
              ("AllM::float4", "1,2.5,-3,4", "ffff", (1, 2.5, -3, 4))]
    source = root / "vector.xml"
    target = root / "vector.bin"
    for kind, components, fmt, values in fields:
        def leaf(value):
            return f'<allm><BoxSize type="{kind}" value="({value})"/></allm>'.encode()
        canonical = compile_xml_bytes(leaf(components))
        for suffix in (",", ",   "):
            raw = leaf(components + suffix)
            source.write_bytes(raw)
            report = compile_job((source, target))
            assert report["status"] == "persisted_readback", (kind, report)
            binary = target.read_bytes()
            expected = struct.pack("<" + fmt, *values)
            assert binary == canonical
            assert binary[8:8 + len(expected)] == expected
            review = Counter()
            verify_bytes(raw, binary, is_action=False, source_review=review)
            assert not review and source.read_bytes() == raw
        words = components.split(",")
        malformed = [",".join(words[:-1]) + ",", components + ",,", "," + components, components + ",16"]
        if kind == "AllM::float4":
            # Three completed tokens followed by a separator are NOT a four-component colour.
            malformed.append("0.32549, 0.294118, 0.352941, ")
        for value in malformed:
            raw = leaf(value)
            source.write_bytes(raw)
            rejected = compile_job((source, target))
            assert rejected["status"] == "failed", (kind, value, rejected)
            assert target.read_bytes() == canonical and source.read_bytes() == raw


def check_native_signed_npc_displacement(root):
    from collections import Counter

    source, target = root / "npc-delta.xml", root / "npc-delta.bin"

    def document(value, owner="Apple::Sdb::Npc", family="Npc"):
        return (
            f'<allm><{family} type="array"><item type="{owner}">'
            f'<DeltaLevel type="uint32" value="{value}"/></item></{family}></allm>'
        ).encode()

    for value, signed in (("-100", -100), ("-2147483648", -2147483648), ("-1.0", -1), ("0", 0)):
        raw = document(value)
        source.write_bytes(raw)
        report = compile_job((source, target))
        assert report["status"] == "persisted_readback", (value, report)
        binary = target.read_bytes()
        assert binary[32:36] == struct.pack("<i", signed)
        review = Counter()
        verify_bytes(raw, binary, is_action=False, source_review=review)
        assert not review and source.read_bytes() == raw

    unchanged = target.read_bytes()
    malformed = (
        document("-100", owner="Apple::Sdb::Other"),
        document("-100", family="Other"),
        document("-2147483649"),
        document("-0.1"),
        document("0.1"),
    )
    for raw in malformed:
        source.write_bytes(raw)
        assert compile_job((source, target))["status"] == "failed"
        assert target.read_bytes() == unchanged and source.read_bytes() == raw


def check_native_quiz_example_name():
    from sbf4_numeric_source import SourceReview

    sample = (b'<allm><QuizInfo type="array"><item type="Apple::Sdb::QuizInfo">'
              b'<ExampleInfos type="array"><item type="Apple::Sdb::QuizInfo::QuizExampleInfo">'
              b'<ExampleId type="wstring" value="Example01"/>'
              b'<ExampleName type="float" value="Quiz.QuizInfo.Quiz01.Example01"/>'
              b'</item></ExampleInfos></item></QuizInfo></allm>')
    marker = b'ExampleName type="float"'
    binary = compile_xml_bytes(sample)
    for alias in (b'wstring', b'locale'):
        authored = sample.replace(marker, b'ExampleName type="' + alias + b'"')
        assert binary == compile_xml_bytes(authored)
    review = SourceReview()
    verify_bytes(sample, binary, is_action=False, source_review=review)
    assert not review and review.type_normalizations == {"native_quiz_example_name_utf16": 1}
    changed_class = b'Apple::Sdb::QuizInfo::QuizExampleInfo"'
    alternatives = (
        sample.replace(b'QuizInfo type="array"', b'Other type="array"').replace(b'</QuizInfo>', b'</Other>'),
        sample.replace(changed_class, changed_class + b' version="(2,0)"'),
        sample.replace(marker, marker + b' version="(2,0)"'),
        sample.replace(b'Quiz.QuizInfo.Quiz01.Example01', b'other-text'),
    )
    for changed in alternatives:
        try:
            compile_xml_bytes(changed)
        except ValueError:
            continue
        raise AssertionError("unsupported QuizInfo path or version accepted")


def check_peer_traversal_depth():
    from xml.etree import ElementTree as XML
    from sbf4_source_types import elements, restore_declared_peers

    root = XML.Element("allm")
    parent = root
    levels = sys.getrecursionlimit() + 8
    siblings = []
    for _ in range(levels):
        siblings.append(XML.SubElement(parent, "ordinary"))
        parent = XML.SubElement(parent, "Nested", type="Game::Data")
    leaves = [
        XML.SubElement(parent, "Count", type="uint32", value="7"),
        XML.SubElement(parent, "Count", value="4"),
        XML.SubElement(parent, "Count", type="uint32", value="8"),
    ]
    assert restore_declared_peers(root) == 1
    assert all(leaf.get("type") == "uint32" for leaf in leaves)
    initial = ((root.tag, "", ""),)
    records = list(elements(root, initial))
    assert [node for _, node in records] == list(root.iter())[1:]
    assert records[-2][0] == initial + (("Nested", "Game::Data", ""),) * levels
    assert [node for _, node in records if node.tag == "ordinary"] == siblings
    print("SBF4 deep source peer traversal preserves explicit order and exact named type")


def check_native_submission_skill():
    from sbf4_numeric_source import SourceReview

    raw = (b'<allm><SubMissionInfo type="array"><item type="Apple::Sdb::SubMissionInfo">'
           b'<CompleteCondition type="Apple::Sdb::SubMissionInfo::Condition">'
           b'<SkillCondition type="Apple::Sdb::SubMission::Condition::SkillConditionInfo">'
           b'<SkillId type="int" value="BurstCharge"/><UseSkillCount type="int" value="20"/>'
           b'</SkillCondition></CompleteCondition></item></SubMissionInfo></allm>')
    observed = compile_xml_bytes(raw)
    declared = raw.replace(b'SkillId type="int"', b'SkillId type="wstring"')
    assert observed == compile_xml_bytes(declared)
    review = SourceReview()
    verify_bytes(raw, observed, is_action=False, source_review=review)
    assert not review and review.type_normalizations == {"native_submission_skill_id_utf16": 1}
    bad = (
        raw.replace(b'BurstCharge', b'BurstChargeUnknown'),
        raw.replace(b'SkillId type="int"', b'SkillId type="int" version="(2,0)"'),
        raw.replace(b'SkillConditionInfo"', b'SkillConditionInfo" version="(2,0)"'),
        raw.replace(b'SubMissionInfo type="array"', b'Other type="array"')
           .replace(b'</SubMissionInfo>', b'</Other>'),
    )
    for changed in bad:
        try:
            compile_xml_bytes(changed)
        except ValueError:
            continue
        raise AssertionError("unsupported SubMission field context accepted")


def check_authored_type_aliases():
    from sbf4_numeric_source import SourceReview
    from sbf4_schema import parse_xml

    body = (b'<AutoHuntingInfo type="Apple::Sdb::AutoHuntingInfo"><StepInfos type="array">'
            b'<item type="Apple::Sdb::AutoHuntingInfo::StepInfo"><Level Type="int" value="4"/>'
            b'</item></StepInfos></AutoHuntingInfo>')
    raw = b'<allm version="(0,0)">' + body + b'</allm>'
    good = raw.replace(b'Type="int"', b'type="int"')
    actual = compile_xml_bytes(raw)
    assert actual == compile_xml_bytes(good)
    review = SourceReview()
    verify_bytes(raw, actual, is_action=False, source_review=review)
    assert not review and review.type_normalizations == {"authored_type_case": 1}
    for bad in (
        raw.replace(b'::StepInfo"', b'::OtherInfo"'),
        raw.replace(b'version="(0,0)"', b'version="(1,0)"'),
        raw.replace(b'Type="int"', b'Type="float"'),
        raw.replace(b'Type="int"', b'type="float" Type="int"'),
    ):
        try:
            compile_xml_bytes(bad)
        except ValueError as failure:
            assert "Untyped leaf" in str(failure) or "Conflicting explicitly" in str(failure)
        else:
            raise AssertionError("unexpected authored type spelling compatibility")
    tree = parse_xml(raw.replace(b'Type="int"', b'Type="int" note="unproven"'))
    assert tree.find(".//Level").get("type") is None
    print("Explicit scoped type spelling equals canonical field; ambiguous contexts refused")


def check_native_status_string_map():
    from sbf4_numeric_source import SourceReview

    pair = (b'<item type="pair"><key type="wstring" value="1"/>'
            b'<value type="float" value="1_"/></item>')
    body = (b'<StatusDeltaInfo type="array"><item type="Apple::Sdb::StatusDeltaInfo">'
            b'<Id type="wstring" value="FixtureOwner"/><StringParams type="associative_array">'
            + pair + b'</StringParams></item></StatusDeltaInfo>')
    raw = b'<allm version="(0,0)">' + body + b'</allm>'
    marker = b'<value type="float"'
    actual = compile_xml_bytes(raw)
    assert actual == compile_xml_bytes(raw.replace(marker, b'<value type="wstring"'))
    review = SourceReview()
    verify_bytes(raw, actual, is_action=False, source_review=review)
    assert not review and review.type_normalizations == {"native_status_delta_string_param_utf16": 1}
    alternatives = (
        raw.replace(b'(0,0)', b'(1,0)'),
        raw.replace(b'::StatusDeltaInfo"', b'::Other"'),
        raw.replace(b'StringParams', b'NumberParams'),
        raw.replace(b'value="1_"', b'value="2_"'),
        raw.replace(b'value="1_"', b'value="0.37.5"'),
        raw.replace(b'key type="wstring"', b'key type="string"'),
        raw.replace(b'value="1"', b'value="14"').replace(b'value="1_"', b'value="14_"'),
        raw.replace(marker, marker + b' version="(1,0)"'),
    )
    for changed in alternatives:
        review = SourceReview()
        verify_bytes(changed, compile_xml_bytes(changed), is_action=False, source_review=review)
        assert review == {"numeric_text_not_fully_consumed": 1} and not review.type_normalizations


if __name__ == "__main__":
    if sys.argv[1:] == ["--authored-type-alias"]:
        check_authored_type_aliases()
        raise SystemExit(0)
    check_authored_type_aliases()
    check_native_status_string_map()
    if sys.argv[1:] == ["--native-status-strings"]:
        raise SystemExit(0)
    if sys.argv[1:] == ["--submission-skill"]:
        check_native_submission_skill()
        raise SystemExit(0)
    if sys.argv[1:] == ["--peer-depth"]:
        check_peer_traversal_depth()
        raise SystemExit(0)
    if sys.argv[1:] == ["--quiz-name"]:
        check_native_quiz_example_name()
        raise SystemExit(0)
    if sys.argv[1:] == ["--subtree-scope"]:
        with tempfile.TemporaryDirectory() as scratch:
            catalog_action_subtrees(Path(scratch))
        raise SystemExit(0)
    if sys.argv[1:] == ["--catalog-scope"]:
        with tempfile.TemporaryDirectory() as scratch:
            catalog_scoped_action(Path(scratch))
        raise SystemExit(0)
    check_native_quiz_example_name()
    check_peer_traversal_depth()
    check_native_submission_skill()
    check_corruption()
    check_matching_bom_blocks()
    check_signed_zero_and_repeated_fields()
    with tempfile.TemporaryDirectory() as temporary:
        check_batch(Path(temporary))
        catalog_scoped_action(Path(temporary))
        catalog_action_subtrees(Path(temporary))
        check_declared_pair_numbers(Path(temporary))
        check_complete_vector_terminators(Path(temporary))
        check_native_signed_npc_displacement(Path(temporary))
    print("SBF4 independent readback: offsets, strings, values and atomic full overlay pass")
