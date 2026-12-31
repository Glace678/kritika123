# 【模块职责】隔离检查语言补丁的拒绝条件，测试只使用自制短文本。
# 【上游入口与下游输出】通过 unittest 调用解释、占位符核验及发布入口，不读取游戏文件。
# 【线程模型与不变量】不允许偏移漂移、重复键、错误版本或输出覆盖。
# 【安全修改指南（供人类与轻量 AI 阅读）】若更改参数语法，先补充会把参数损坏的逆向单测。

from hashlib import sha256
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
import subprocess
import sys
import unittest

from . import SOURCE, publish
from .catalog import Edit
from .evidence import SPEAKER, expected, stage_key, xml_source
from .polish import Polish, entry, replace


def line(text):
    return ('tr "Sample.Key" = "' + text + '"\r\n').encode("utf-8")


def change(text, target, kind="translation"):
    data = line(text)
    edit = Edit(sha256(data).hexdigest(), 0, len(text), target, kind)
    return replace(data, text, edit)


class PolishTest(unittest.TestCase):
    def test_text_cli_does_not_require_rendering_packages(self):
        result = subprocess.run(
            [sys.executable, "-B", "-S", "-m", "kritika_client_toolkit", "localization-polish", "--help"],
            cwd=Path(__file__).resolve().parents[2], capture_output=True, timeout=10,
        )
        self.assertEqual(result.returncode, 0, result.stderr.decode(errors="replace"))
        self.assertIn(b"--inline-xml", result.stdout)

    def test_quotes_are_not_terminators(self):
        text = '“猫” "按钮" ' + r'\n\"'
        self.assertEqual(("Sample.Key", text), entry(line(text)))

    def test_protect_placeholders_and_escaped_quotes(self):
        value = r'<b>%foo%% %bar%</b>\"'
        for target in [r"<b>%bar%% %foo%</b>\"" , r"<b>%foo% %bar%</b>\"", value[:-2], value[3:]]:
            with self.subTest(target=target), self.assertRaises(ValueError):
                change(value, target)
        self.assertEqual("字" + value, change(value, "字" + value))

    def test_argument_types_indices_and_precision_survive_publication(self):
        for source, changed in [
            ("数值 %d", "含义 %s"), ("数值 %lld", "含义 %d"),
            ("名额 {0}", "名额 {1}"), ("分值 {1:F2}", "分值 {1:F1}"),
            ("左对齐 {0,-5}", "右对齐 {0,5}"), ("值 %.*f", "值 %f"),
            ("名字 %1$s、数量 %2$d", "名字 %1$d、数量 %2$s"),
        ]:
            with self.subTest(source=source):
                with self.assertRaises(ValueError):
                    change(source, changed)
                self.assertEqual("新" + source, change(source, "新" + source))

    def test_reviewed_item_labels_are_literal_but_parameters_still_match(self):
        def labeled(source, target):
            record = line(source)
            edit = Edit(sha256(record).hexdigest(), 0, len(source), target, "translation", True)
            return replace(record, source, edit)

        source = "{已有素材} {[头部]神木.술} × {0} %player%"
        target = "{已有素材} {[头部]神木·术} × {0} %player%"
        self.assertEqual(labeled(source, target), target)
        with self.assertRaises(ValueError):
            change(source, target)
        for broken in (target.replace("{0}", "{1}"), target.replace("%player%", "%other%"),
                       target.replace("·术}", "·术"), target.replace("{已有素材}", "{0坏}"),
                       target.replace("{已有素材}", "已有素材")):
            with self.subTest(broken=broken), self.assertRaises(ValueError):
                labeled(source, broken)

    def test_only_reviewed_newline_may_change(self):
        self.assertEqual(r"甲\n乙", change(r"甲\\n乙", r"甲\n乙", "escape"))
        with self.assertRaises(ValueError):
            change(r"甲\\n乙", r"甲\n乙")

    def test_key_or_revision_drift(self):
        row = line("甲")
        edit = Edit(sha256(row).hexdigest(), 0, 1, "乙", "translation")
        with self.assertRaises(ValueError):
            replace(line("丙"), "丙", edit)
        with self.assertRaises(ValueError):
            entry(row.rstrip())

    def test_duplicate(self):
        scan = Polish()
        row = line("甲")
        self.assertEqual(row, scan.translate(row))
        with self.assertRaises(ValueError):
            scan.translate(row)

    def test_layout_and_empty_input(self):
        with self.assertRaises(ValueError):
            Polish().scan(BytesIO(), BytesIO())
        with self.assertRaises(ValueError):
            entry(b'tr "" = "none"\r\n')

    def test_no_alias(self):
        with TemporaryDirectory() as temp:
            root = Path(temp)
            src = root / SOURCE
            src.write_bytes(line("己"))
            with self.assertRaises(ValueError):
                publish(src, root / "copy")
            self.assertFalse((root / "copy").exists())
            self.assertEqual(line("己"), src.read_bytes())

    def test_unknown_is_not_a_number(self):
        scan = Polish({"Sample.Key": "未知"})
        self.assertEqual(scan.translate(line("???")), line("未知"))
        with self.assertRaises(ValueError):
            Polish({"Sample.Key": "未知"}).translate(line("推荐战斗力[1,000]"))

    def test_exact_membership(self):
        table = expected()
        self.assertEqual(len(table), 102)
        for key in [SPEAKER, stage_key(1), stage_key(20), stage_key(100), stage_key(180)]:
            self.assertIn(key, table)
        for number in [0, 21, 49, 99, 181]:
            self.assertNotIn(stage_key(number), table)

    def test_regional_xml_never_silently_overruled(self):
        with TemporaryDirectory() as temp:
            root = Path(temp)
            (root / "ArenaInfo_CN.xml").write_text("<new/>", encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "Regional source"):
                xml_source(root, "ArenaInfo.xml")

    def test_strict_source(self):
        with self.assertRaises(ValueError):
            change("甲", "가")
        with self.assertRaises(ValueError):
            change("甲", "甲")
        with self.assertRaises(ValueError):
            change("甲", "乙\n丙")
