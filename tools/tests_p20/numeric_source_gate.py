# 【模块职责】用手写明文证明原读值和无损目标不同，校验全量新覆盖目录拒绝未佐证数值。
# 【上游入口与下游输出】从正式单份/全量入口与独立 cursor 回读验证真实文件，不需要游戏原件。
# 【线程模型与不变量】只写新临时目录；无歧义输入可通过，旧热资源兼容路径字节不动。
# 【安全修改指南】先验证每个正例及反例；不能为一份新表静默删尾数、猜浮点向量或覆盖原件。
import ast
from collections import Counter
from dataclasses import dataclass
from hashlib import sha256
import io
from pathlib import Path
import re
import subprocess
import sys
from tempfile import TemporaryDirectory
import tokenize

TOOLS = Path(__file__).resolve().parents[2] / "kritika_test/tools"
sys.path.insert(0, str(TOOLS))
from compile_sbf4 import compile_xml_bytes
from sbf4_roundtrip_verify import verify_bytes

CASES = (
    ("float", "1.2broken", "numeric_text_not_fully_consumed"),
    ("float", "1Ff", "numeric_text_not_fully_consumed"),
    ("int", "3.9", "integer_truncated_or_wrapped"),
    ("uint", "-1", "integer_truncated_or_wrapped"),
    ("bool", "typo", "implicit_boolean"),
    ("bool", "FALSE", None),
    ("float3", "3", "implicit_vector_components"),
    ("int2", "(2,3,4)", "implicit_or_discarded_vector_components"),
    ("float3", "(1., -2.5f, 3e-5)", None),
    ("float", "-0.", None),
    ("uint", "0xff", None),
    ("int64", "9007199254740993.0", None),
    ("int64", "9007199254740993.5", "integer_truncated_or_wrapped"),
    ("double", "1 2", "numeric_text_not_fully_consumed"),
    ("float", "", "implicit_empty_number"),
)


def xml(kind, text):
    return f'<Fixture><Value type="{kind}" value="{text}"/></Fixture>'.encode()


def verify_cases():
    exact = compile_xml_bytes(xml("int64", "9007199254740993.0"))
    assert exact == compile_xml_bytes(xml("int64", "9007199254740993"))
    for kind, text, expected in CASES:
        raw = xml(kind, text)
        result = compile_xml_bytes(raw)
        review = Counter()
        verify_bytes(raw, result, is_action=False, source_review=review)
        assert review == (Counter({expected: 1}) if expected else Counter()), (kind, text, review)


def event_target(name, count, token, version="(0,0)"):
    return (f'<allm version="{version}"><EventOptionInfo type="array">'
            f'<item type="Apple::Sdb::EventOptionInfo"><Id type="wstring" value="{name}"/>'
            '<Condition type="Apple::Sdb::EventOptionInfo::ConditionInfo">'
            '<TargetCondition type="Apple::Sdb::EventOptionInfo::ConditionInfo::TargetConditionInfo">'
            '<TargetType type="TargetType" value="ENEMY"/>'
            f'<TargetCount type="int" value="{count}"/>'
            '<DistanceCondition type="SortType" value="ASCENDING"/>'
            f'<OnlyHitTarget type="bool" value="{token}"/>'
            '</TargetCondition></Condition></item></EventOptionInfo></allm>').encode()


def verify_native_event_target_values():
    from sbf4_numeric_source import SourceReview
    for owner, count, token in (("GoingWild", 100, "HIT"), ("EO_LG_FG_Lower_01", 1, "ture")):
        raw = event_target(owner, count, token)
        binary = compile_xml_bytes(raw)
        assert binary == compile_xml_bytes(event_target(owner, count, "true"))
        review = SourceReview()
        verify_bytes(raw, binary, is_action=False, source_review=review)
        assert not review and review.normalizations == {"native_event_option_only_hit_target_true": 1}
    negative = (
        event_target("EO_MYTH_FG_Lower_02", 1, "ture"),
        event_target("GoingWild", 1, "HIT"),
        event_target("GoingWild", 100, "ture"),
        event_target("GoingWild", 100, "HIT", "(1,0)"),
        event_target("GoingWild", 100, "HIT").replace(b'value="ASCENDING"', b'value="DESCENDING"'),
        event_target("GoingWild", 100, "HIT").replace(b'<OnlyHitTarget', b'<OtherFlag'),
        event_target("GoingWild", 100, "HIT").replace(b'<OnlyHitTarget', b'<OnlyHitTarget version="(0,0)"'),
    )
    for raw in negative:
        review = SourceReview()
        binary = compile_xml_bytes(raw)
        verify_bytes(raw, binary, is_action=False, source_review=review)
        assert review == {"implicit_boolean": 1} and not review.normalizations


def event_duration(owner, value="", version="(0,0)"):
    return (f'<allm version="{version}"><EventOptionInfo type="array">'
            f'<item type="Apple::Sdb::EventOptionInfo"><Id type="wstring" value="{owner}"/>'
            '<Condition type="Apple::Sdb::EventOptionInfo::ConditionInfo">'
            '<InvokeCondition type="InvokeConditionType" value="USE_SKILL"/>'
            '<AdditionalInvokeMatchingIds type="array">'
            '<item type="wstring" value="JOJARYONG"/></AdditionalInvokeMatchingIds>'
            f'<Duration type="float" value="{value}"/><OnceAvailableOnSector type="bool" value="false"/>'
            '<Probability type="float" value="1"/>'
            '<TargetCondition type="Apple::Sdb::EventOptionInfo::ConditionInfo::TargetConditionInfo">'
            '<TargetType type="TargetType" value="SELF"/><TargetCount type="int" value="1"/>'
            '<DistanceCondition type="SortType" value="ASCENDING"/><OnlyHitTarget type="bool" value="true"/>'
            '</TargetCondition><Conditions type="array"/></Condition></item></EventOptionInfo></allm>').encode()


def verify_native_event_duration_values():
    from sbf4_numeric_source import SourceReview
    raw = event_duration("AL_CO_HI_01")
    binary = compile_xml_bytes(raw)
    assert binary == compile_xml_bytes(event_duration("AL_CO_HI_01", "0"))
    proof = SourceReview()
    verify_bytes(raw, binary, is_action=False, source_review=proof)
    assert not proof and proof.normalizations == {"native_event_option_duration_zero": 1}
    negative = (
        event_duration("AL_CO_HI_05"),
        event_duration("AL_CO_HI_01", version="(1,0)"),
        raw.replace(b"JOJARYONG", b"OtherSkill"),
        raw.replace(b'value="USE_SKILL"', b'value="HIT"'),
        raw.replace(b'value="SELF"', b'value="ENEMY"'),
        raw.replace(
            b'<OnceAvailableOnSector type="bool" value="false"',
            b'<OnceAvailableOnSector type="bool" value="true"',
        ),
        raw.replace(b'<Probability type="float" value="1"', b'<Probability type="float" value="0.5"'),
    )
    for sample in negative:
        proof = SourceReview()
        verify_bytes(sample, compile_xml_bytes(sample), is_action=False, source_review=proof)
        assert proof == {"implicit_empty_number": 1} and not proof.normalizations


def verify_unsigned_literals():
    from compile_sbf4 import compile_job

    with TemporaryDirectory() as work:
        root = Path(work)
        source = root / "validation.xml"
        valid = [("uint16", "65535u"), ("uint32", "0U"), ("uint32", "1000000U"),
                 ("uint64", "18446744073709551615U")]
        for kind, token in valid:
            source.write_bytes(xml(kind, token))
            output = root / (token + ".sbf4")
            assert compile_job((source, output))["status"] == "persisted_readback"
            assert output.read_bytes() == compile_xml_bytes(xml(kind, token[:-1]))
            verify_bytes(source.read_bytes(), output.read_bytes(), is_action=False)
        denied = [("uint32", "4294967296U"), ("uint16", "65536u"), ("uint32", "010U"),
                  ("uint32", "-1u"), ("uint32", "5.0u"), ("int", "5U"),
                  ("uint32", "5 U"), ("uint32", "5UU"), ("uint64", "18446744073709551616U")]
        for kind, token in denied:
            source.write_bytes(xml(kind, token))
            output = root / "must-not-appear.sbf4"
            assert compile_job((source, output))["status"] == "failed", (kind, token)
            assert not output.exists()


def full(source, destination):
    args = [sys.executable, str(TOOLS / "compile_sbf4.py"), "--batch", "--all-xml", "--jobs", "1"]
    return subprocess.run([*args, str(source), str(destination)], capture_output=True, text=True)


def verify_atomic():
    with TemporaryDirectory() as work:
        root = Path(work)
        source = root / "inputs"
        source.mkdir()
        first = source / "known.xml"
        first.write_bytes(xml("float", "1.25f"))
        assert full(source, root / "good").returncode == 0
        assert (root / "good" / "known.xml").read_bytes() == compile_xml_bytes(first.read_bytes())
        suspect = source / "other.xml"
        suspect.write_bytes(xml("uint", "-1"))
        old = sha256(suspect.read_bytes()).digest()
        result = full(source, root / "bad")
        assert result.returncode != 0 and "integer_truncated_or_wrapped" in result.stderr
        assert not (root / "bad").exists() and not list(root.glob(".sbf4-batch-*"))
        assert sha256(suspect.read_bytes()).digest() == old


SBF4_ADVERSARIAL_CASES = (
    ("float", "nan", "nonfinite"),
    ("float", "inf", "nonfinite"),
    ("float", "-inf", "nonfinite"),
    ("float", "1e40", "outside float range"),
    ("float", "1e-50", "nonzero_float_rounded_to_zero"),
    ("float", "\u202e1.5", "numeric_text_not_fully_consumed"),
    ("float", "\ufeff1.5", "numeric_text_not_fully_consumed"),
    ("int", "1.5e0", "not an exactly representable SBF4 integer"),
    ("float3", "(1.0, nan, 0.5)", "nonfinite"),
    ("float3", "(1.0, 1e-50, 0.5)", "nonzero_float_rounded_to_zero"),
)

_SOURCE_CLAIM_RE = re.compile(
    r"\b(?:source|numeric[-_]source|source[-_]ref|sha256)\s*:", re.IGNORECASE
)
_STRICT_SOURCE_RE = re.compile(
    r"\bsource\s*:\s*([^\s,;|#]+)(?:\s*[,;|]?\s+)sha256:([0-9a-f]{64})(?:\s|$)"
)
_CONTAINER_NODES = (ast.List, ast.Tuple, ast.Set, ast.Dict)
_NON_DECIMAL_PREFIXES = ("0x", "0o", "0b")


@dataclass(frozen=True)
class NumericViolation:
    filename: str
    line: int
    col: int
    category: str
    raw_token: str
    detail: str


def _normalize_rel_path(raw_path):
    candidate = raw_path.replace("\\", "/")
    path_obj = Path(candidate)
    if path_obj.is_absolute() or ".." in path_obj.parts or ":" in candidate:
        return None
    return path_obj.as_posix()


def _verify_digest(rel_path, digest, evidence_registry, base_dir):
    if evidence_registry is not None and rel_path in evidence_registry:
        expected = str(evidence_registry[rel_path])
        return expected == digest
    if base_dir is None:
        return False
    root = Path(base_dir).resolve()
    target = (root / rel_path).resolve()
    if not target.is_relative_to(root) or not target.is_file():
        return False
    return sha256(target.read_bytes()).hexdigest() == digest


def _scan_tokens(source_text, filename, evidence_registry, base_dir):
    numbers = {}
    verified_lines = set()
    forged = []
    tokens = tokenize.generate_tokens(io.StringIO(source_text).readline)
    for tok in tokens:
        if tok.type == tokenize.NUMBER:
            numbers[tok.start] = tok.string
            continue
        if tok.type != tokenize.COMMENT or not _SOURCE_CLAIM_RE.search(tok.string):
            continue
        match = _STRICT_SOURCE_RE.search(tok.string)
        rel = _normalize_rel_path(match.group(1)) if match else None
        digest = match.group(2) if match else ""
        if rel and _verify_digest(rel, digest, evidence_registry, base_dir):
            verified_lines.add(tok.start[0])
            continue
        forged.append(NumericViolation(
            filename, tok.start[0], tok.start[1], "forged_source_exemption",
            tok.string.strip(), "invalid or unverified source sha256 annotation",
        ))
    return numbers, verified_lines, forged


def _is_numeric_constant(node):
    return (
        isinstance(node, ast.Constant)
        and isinstance(node.value, (int, float, complex))
        and not isinstance(node.value, bool)
    )


def _is_unary_numeric(node):
    return (
        isinstance(node, ast.UnaryOp)
        and isinstance(node.op, (ast.UAdd, ast.USub))
        and _is_numeric_constant(node.operand)
    )


def _is_exempt_small_int(node, value, parents):
    if type(value) is not int or value not in (-1, 0, 1) or not parents:
        return False
    parent = parents[-1]
    if isinstance(parent, ast.Slice):
        return True
    if isinstance(parent, ast.Subscript) and parent.slice is node:
        return True
    if isinstance(parent, ast.Call) and isinstance(parent.func, ast.Name):
        return parent.func.id == "range" and node in parent.args
    return False


def _is_in_default_arg(node, parents):
    chain = [*parents, node]
    for idx, parent in enumerate(parents):
        if not isinstance(parent, ast.arguments):
            continue
        child = chain[idx + 1]
        if child in parent.defaults or child in parent.kw_defaults:
            return True
    return False


def _has_verified_provenance(node, parents, verified_lines):
    lines = {node.lineno, node.lineno - 1}
    for ancestor in parents:
        if isinstance(ancestor, ast.stmt):
            lines.add(ancestor.lineno)
            lines.add(ancestor.lineno - 1)
    return bool(lines & verified_lines)


def _classify_numeric(node, parents, raw_token):
    if _is_in_default_arg(node, parents):
        return "default_argument"
    if any(isinstance(anc, _CONTAINER_NODES) for anc in parents):
        return "container_coefficient"
    unsigned = raw_token.lstrip("+-").lower()
    if unsigned.startswith(_NON_DECIMAL_PREFIXES):
        return "non_decimal_literal"
    if "e" in unsigned:
        return "scientific_literal"
    if "_" in raw_token:
        return "underscored_literal"
    if isinstance(node, ast.UnaryOp):
        return "unary_numeric_literal"
    return "hardcoded_numeric_literal"


def _extract_numeric(node, numbers):
    if _is_unary_numeric(node):
        sign = "-" if isinstance(node.op, ast.USub) else "+"
        operand = node.operand
        raw = sign + numbers.get((operand.lineno, operand.col_offset), str(operand.value))
        value = -operand.value if sign == "-" else +operand.value
        return value, raw, operand
    if _is_numeric_constant(node):
        raw = numbers.get((node.lineno, node.col_offset), str(node.value))
        return node.value, raw, None
    return None, "", None


def scan_python_source(source_text, *, evidence_registry=None, base_dir=None, filename="<memory>"):
    """Scan Python source using AST + tokenize dual channels for unverified numeric literals."""
    numbers, verified_lines, violations = _scan_tokens(
        source_text, filename, evidence_registry, base_dir
    )
    tree = ast.parse(source_text, filename=filename)
    consumed = set()

    def walk(node, parents):
        if id(node) in consumed:
            return
        value, raw_token, inner = _extract_numeric(node, numbers)
        if inner is not None:
            consumed.add(id(inner))
        if value is not None:
            exempt = (
                _is_exempt_small_int(node, value, parents)
                or _has_verified_provenance(node, parents, verified_lines)
            )
            if not exempt:
                category = _classify_numeric(node, parents, raw_token)
                violations.append(NumericViolation(
                    filename, node.lineno, node.col_offset, category,
                    raw_token, f"unverified numeric literal: {raw_token}",
                ))
            return
        next_parents = [*parents, node]
        for child in ast.iter_child_nodes(node):
            walk(child, next_parents)

    walk(tree, [])
    return sorted(violations, key=lambda item: (item.line, item.col, item.category))


def scan_python_file(path, *, evidence_registry=None, base_dir=None):
    """Scan a Python file on disk for unverified numeric literals and forged comments."""
    file_path = Path(path)
    resolved_base = base_dir
    if resolved_base is None and evidence_registry is None:
        resolved_base = file_path.resolve().parent
    return scan_python_source(
        file_path.read_text(encoding="utf-8"),
        evidence_registry=evidence_registry,
        base_dir=resolved_base,
        filename=str(file_path),
    )


def evaluate_sbf4_sample(kind, text):
    """Compile a single SBF4 XML leaf sample via compile_job and report status + atomicity."""
    from compile_sbf4 import compile_job

    with TemporaryDirectory() as work:
        root = Path(work)
        source = root / "sample.xml"
        output = root / "sample.sbf4"
        source.write_bytes(xml(kind, text))
        result = compile_job((source, output))
        return result["status"], result, output.exists()


def verify_sbf4_adversarial():
    """Lock down 10 adversarial SBF4 inputs and confirm -0xff remains a valid integer token."""
    for kind, text, expected_fragment in SBF4_ADVERSARIAL_CASES:
        status, result, exists = evaluate_sbf4_sample(kind, text)
        assert status == "failed", (kind, text, status, result)
        assert not exists, (kind, text, "must not persist failed output")
        assert expected_fragment in result.get("reason", ""), (kind, text, result)
    status, result, exists = evaluate_sbf4_sample("int", "-0xff")
    assert status == "persisted_readback" and exists, result
    neg_hex_bin = compile_xml_bytes(xml("int", "-0xff"))
    assert neg_hex_bin == compile_xml_bytes(xml("int", "-255"))
    review = Counter()
    verify_bytes(xml("int", "-0xff"), neg_hex_bin, is_action=False, source_review=review)
    assert review == Counter(), review


if __name__ == "__main__":
    verify_cases()
    verify_native_event_target_values()
    verify_native_event_duration_values()
    verify_unsigned_literals()
    verify_atomic()
    verify_sbf4_adversarial()
    print(
        f"SBF4 numeric source: {len(CASES)} leaf cases + {len(SBF4_ADVERSARIAL_CASES)} "
        "adversarial cases; clean full overlay and atomic rejection verified"
    )
