# 【职责】独立验证仅证实的对白位置和时长零值。
# 【上下游】自有最小XML、实际SBF4编译与独立回读。
# 【不变量】改动原文SHA后空值仍须拒绝，不默认填零。
# 【修改指南】真实原版Native行位点和535对照另有固定证据。
from hashlib import sha256
from pathlib import Path
import sys
import unittest
from tempfile import TemporaryDirectory
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "kritika_test/tools"))
from compile_sbf4 import compile_job, compile_xml_bytes
import sbf4_native_cinematic as pins
from sbf4_roundtrip_verify import verify_bytes


class CinematicPins(unittest.TestCase):
    def test_exact_source_two_fields_and_unrelated_empty_refused(self):
        raw = (b'<allm version="(0, 0)"><CinematicDialogInfos type="array">'
               b'<item type="Apple::Sdb::CinematicDialogInfo"><Id type="wstring" value="CD_Ep02Stage01_004"/>'
               b'<Dialogs type="array"><item type="Apple::Sdb::CinematicDialogInfo::Dialog">'
               b'<Position type="int" value=""/><Duration type="float" value=""/>'
               b'</item></Dialogs></item></CinematicDialogInfos></allm>')
        with patch.object(pins, "CINEMATIC_SOURCE", sha256(raw).hexdigest()):
            binary = compile_xml_bytes(raw)
            self.assertEqual(binary, compile_xml_bytes(raw.replace(b'value=""', b'value="0"')))
            verify_bytes(raw, binary, is_action=False)
            with TemporaryDirectory() as folder:
                src, dst = Path(folder) / "raw.xml", Path(folder) / "cache.bin"
                src.write_bytes(raw.replace(b"CD_Ep02Stage01_004", b"Different"))
                dst.write_bytes(b"verified prior cache")
                self.assertEqual(compile_job((src, dst))["status"], "failed")
                self.assertEqual(dst.read_bytes(), b"verified prior cache")


if __name__ == "__main__":
    unittest.main()
