# 【职责】验证源物理闭合边界，只修复已知确证的根结束位置。
# 【输入输出】正常编译入口接收确证与变更后的夹具，核对原回读和保留的目标。
# 【不变量】原字段数值不变；空Price仍拒收，明文清单读取不做修复。
# 【修改指南】保留精确源哈希、独立回读和原目标字节的正反例。
from collections import Counter
from hashlib import sha256
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch
from xml.etree import ElementTree as ET
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "kritika_test/tools"))
import sbf4_xml_physical as physical
from sbf4_schema import source_document
from compile_sbf4 import compile_job, compile_xml_bytes
from sbf4_roundtrip_verify import verify_bytes


def row(key, price):
    return ('<item type="Apple::Sdb::EnchantInfo"><Id type="Apple::IdType" value="' +
            key + '"/><Price type="int" value="' + price + '"/></item>\r\n')


def source(first, last):
    header = '<?xml version="1.0" encoding="UTF-16"?>\r\n<allm><EnchantInfo type="array">\r\n'
    closing = physical.ENCHANT_CLOSING_PAIR
    raw = header + first + closing + last
    fixed = header + first + last + closing
    return raw.encode("utf-16"), fixed.encode("utf-16")


class EnchantRootBoundary(unittest.TestCase):
    def test_exact_identity_repairs_only_the_wrapper_position(self):
        raw, canonical = source(row("A", "7"), row("B", "13"))
        with tempfile.TemporaryDirectory() as directory:
            src = Path(directory) / "source.xml"
            target = Path(directory) / "prior.bin"
            src.write_bytes(raw)
            with patch.object(physical, "ENCHANT_PREMATURE_CLOSE_SOURCE", sha256(raw).hexdigest()):
                counts = Counter()
                got = source_document(raw, counts)
                self.assertEqual(ET.tostring(got), ET.tostring(ET.fromstring(canonical)))
                self.assertEqual(counts, {"enchant_premature_root_close": 1})
                self.assertEqual(compile_job((src, target))["status"], "persisted_readback")
                binary = target.read_bytes()
                self.assertEqual(binary, compile_xml_bytes(canonical))
                verify_bytes(raw, binary, is_action=False)
                changed = raw.replace("13".encode("utf-16-le"), "14".encode("utf-16-le"))
                src.write_bytes(changed)
                self.assertEqual(compile_job((src, target))["status"], "failed")
                self.assertEqual(target.read_bytes(), binary)
                with self.assertRaises(ET.ParseError):
                    physical.plain_document(raw)
            self.assertEqual(compile_job((src, target))["status"], "failed")

    def test_empty_price_is_still_refused_after_physical_repair(self):
        raw, _ = source(row("A", "7"), row("B", ""))
        with tempfile.TemporaryDirectory() as directory:
            src = Path(directory) / "source.xml"
            target = Path(directory) / "prior.bin"
            src.write_bytes(raw)
            target.write_bytes(b"previous")
            with patch.object(physical, "ENCHANT_PREMATURE_CLOSE_SOURCE", sha256(raw).hexdigest()):
                result = compile_job((src, target))
                self.assertEqual(result["status"], "failed")
                self.assertEqual(result["source_contract"], {"implicit_empty_number": 1})
                self.assertEqual(target.read_bytes(), b"previous")


if __name__ == "__main__":
    unittest.main()
