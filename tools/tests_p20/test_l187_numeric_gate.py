# 【模块职责】以纯标准库 unittest 验证 numeric_source_gate 的 25 组对抗绕过检出率与零误报率。
# 【上游入口与下游输出】直接导入 numeric_source_gate 扫描接口与 SBF4 评估器，不改任何原版数据或工具源码。
# 【线程模型与不变量】所有磁盘校验夹具只写临时目录；25 组对抗样本须 100% 拦截，合法溯源样本误报率 0%。
# 【安全修改指南】新增绕过变体时同时补齐正例对照，保持无第三方依赖、单测独立可复现。
from hashlib import sha256
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import numeric_source_gate as gate

VALID_TABLE_REL = "tables/skill_scaling.xml"
VALID_TABLE_BYTES = b'<SkillTable><CritRate type="float" value="0.25"/></SkillTable>'
VALID_TABLE_SHA = sha256(VALID_TABLE_BYTES).hexdigest()
VALID_REGISTRY = {VALID_TABLE_REL: VALID_TABLE_SHA}
WRONG_SHA = "a" * 64

PYTHON_ADVERSARIAL_VARIANTS = (
    ("sci_notation", "RATE = 1.5e-3\n", "scientific_literal"),
    ("neg_unary_const", "OFFSET = -42\n", "unary_numeric_literal"),
    ("pos_unary_float", "BONUS = +3.14\n", "unary_numeric_literal"),
    ("hex_literal", "MASK = 0x1A2B\n", "non_decimal_literal"),
    ("neg_hex_literal", "NEG_HEX = -0xff\n", "non_decimal_literal"),
    ("octal_literal", "PERM = 0o755\n", "non_decimal_literal"),
    ("binary_literal", "FLAGS = 0b101101\n", "non_decimal_literal"),
    ("underscored_literal", "CAP = 1_000_000\n", "underscored_literal"),
    ("list_coefficients", "WEIGHTS = [0.25, 0.75]\n", "container_coefficient"),
    (
        "nested_dict_tuple_set",
        'CURVE = {"crit": (1.5, 2.25), "tiers": {3, 5}}\n',
        "container_coefficient",
    ),
    (
        "pos_default_arg",
        "def scale(dmg, mult=1.35):\n    return dmg * mult\n",
        "default_argument",
    ),
    (
        "kwonly_default_arg",
        "def cap(val, *, limit=9999):\n    return min(val, limit)\n",
        "default_argument",
    ),
    (
        "forged_missing_sha",
        "CRIT = 0.25  # source: original_table.xml\n",
        "forged_source_exemption",
    ),
    (
        "forged_bad_sha_prefix",
        "CRIT = 0.25  # source: original_table.xml sha256:1234abcd\n",
        "forged_source_exemption",
    ),
    (
        "forged_wrong_sha_digest",
        f"CRIT = 0.25  # source: {VALID_TABLE_REL} sha256:{WRONG_SHA}\n",
        "forged_source_exemption",
    ),
)

SBF4_ADVERSARIAL_VARIANTS = gate.SBF4_ADVERSARIAL_CASES


class TestL187NumericGate(unittest.TestCase):
    def test_python_adversarial_15_variants_100_percent_detected(self):
        self.assertEqual(len(PYTHON_ADVERSARIAL_VARIANTS), 15)
        detected = 0
        for name, code, expected_category in PYTHON_ADVERSARIAL_VARIANTS:
            with self.subTest(variant=name):
                violations = gate.scan_python_source(
                    code, evidence_registry=VALID_REGISTRY, filename=f"{name}.py"
                )
                categories = {v.category for v in violations}
                self.assertIn(expected_category, categories, (name, violations))
                detected += 1
        self.assertEqual(detected, 15)

    def test_sbf4_adversarial_10_variants_100_percent_rejected(self):
        self.assertEqual(len(SBF4_ADVERSARIAL_VARIANTS), 10)
        rejected = 0
        for kind, text, expected_reason in SBF4_ADVERSARIAL_VARIANTS:
            with self.subTest(kind=kind, text=text):
                status, result, exists = gate.evaluate_sbf4_sample(kind, text)
                self.assertEqual(status, "failed", result)
                self.assertFalse(exists, "failed SBF4 output must not be persisted")
                self.assertIn(expected_reason, result.get("reason", ""), result)
                rejected += 1
        self.assertEqual(rejected, 10)

    def test_combined_25_adversarial_detection_rate(self):
        py_hits = sum(
            1
            for name, code, _ in PYTHON_ADVERSARIAL_VARIANTS
            if gate.scan_python_source(code, evidence_registry=VALID_REGISTRY, filename=f"{name}.py")
        )
        sbf4_hits = sum(
            1
            for kind, text, _ in SBF4_ADVERSARIAL_VARIANTS
            if gate.evaluate_sbf4_sample(kind, text)[0] == "failed"
        )
        self.assertEqual(py_hits + sbf4_hits, 25)

    def test_forged_comment_edge_cases_rejected(self):
        upper_sha = VALID_TABLE_SHA.upper()
        forged_cases = (
            f"X = 12.5  # source: {VALID_TABLE_REL} sha256:{upper_sha}\n",
            f"X = 12.5  # source: tables/missing.xml sha256:{VALID_TABLE_SHA}\n",
            f"X = 12.5  # source: ../escape.xml sha256:{VALID_TABLE_SHA}\n",
            "X = 12.5  # sha256:not-a-valid-hash\n",
        )
        for code in forged_cases:
            with self.subTest(code=code.strip()):
                violations = gate.scan_python_source(code, evidence_registry=VALID_REGISTRY)
                categories = {v.category for v in violations}
                self.assertIn("forged_source_exemption", categories)
                self.assertIn("hardcoded_numeric_literal", categories)

    def test_legitimate_registry_provenance_zero_false_positives(self):
        code = (
            f"# source: {VALID_TABLE_REL} sha256:{VALID_TABLE_SHA}\n"
            "CRIT_RATE = 0.25\n"
            f"WEIGHTS = [0.25, 0.75]  # source: {VALID_TABLE_REL} sha256:{VALID_TABLE_SHA}\n"
            f"# source: {VALID_TABLE_REL} sha256:{VALID_TABLE_SHA}\n"
            "TABLE = {\n"
            '    "base": 1.5e-2,\n'
            '    "mask": 0x10,\n'
            "}\n"
            f"# source: {VALID_TABLE_REL} sha256:{VALID_TABLE_SHA}\n"
            "def apply_scale(v, mult=1.25, *, cap=1000):\n"
            "    return min(v * mult, cap)\n"
        )
        violations = gate.scan_python_source(code, evidence_registry=VALID_REGISTRY)
        self.assertEqual(violations, [])

    def test_legitimate_disk_file_scan_zero_false_positives(self):
        with TemporaryDirectory() as work:
            root = Path(work)
            table_file = root / VALID_TABLE_REL
            table_file.parent.mkdir(parents=True, exist_ok=True)
            table_file.write_bytes(VALID_TABLE_BYTES)
            py_file = root / "tool.py"
            py_file.write_text(
                f"# source: {VALID_TABLE_REL} sha256:{VALID_TABLE_SHA}\n"
                "CRIT_RATE = 0.25\n",
                encoding="utf-8",
            )
            self.assertEqual(gate.scan_python_file(py_file, base_dir=root), [])

            tampered = root / "tampered.py"
            tampered.write_text(
                f"# source: {VALID_TABLE_REL} sha256:{WRONG_SHA}\n"
                "CRIT_RATE = 0.25\n",
                encoding="utf-8",
            )
            tampered_violations = gate.scan_python_file(tampered, base_dir=root)
            self.assertIn("forged_source_exemption", {v.category for v in tampered_violations})

    def test_small_index_slice_range_integers_zero_false_positives(self):
        code = (
            "def pick(items):\n"
            "    head = items[0]\n"
            "    tail = items[-1]\n"
            "    mid = items[1:-1]\n"
            "    rev = items[::-1]\n"
            "    acc = []\n"
            "    for idx in range(0, len(items), 1):\n"
            "        acc.append(items[idx])\n"
            "    for idx in range(len(items), 0, -1):\n"
            "        acc.append(rev[0])\n"
            "    return head, tail, mid, acc\n"
        )
        self.assertEqual(gate.scan_python_source(code), [])

    def test_sbf4_negative_hex_positive_case_accepted(self):
        status, result, exists = gate.evaluate_sbf4_sample("int", "-0xff")
        self.assertEqual(status, "persisted_readback", result)
        self.assertTrue(exists)


if __name__ == "__main__":
    unittest.main()
