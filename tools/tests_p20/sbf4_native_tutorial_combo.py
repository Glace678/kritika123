# 【职责】只核查精确原生教程映射的空Combo Time恢复边界。
# 【上下游】实际SBF4独立读回，本地小型自有XML。
# 【不变量】未授权的源SHA或不同键不获默认零；错误编译不替换有效输出。
# 【修改指南】13原生owner和11显式时长对照另有固定真实证据。
from hashlib import sha256
from pathlib import Path
import sys
import unittest
from tempfile import TemporaryDirectory
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "kritika_test/tools"))
from compile_sbf4 import compile_job, compile_xml_bytes
import sbf4_native_tutorial_combo as pins
from sbf4_roundtrip_verify import verify_bytes


class TutorialPins(unittest.TestCase):
    def test_exact_source_and_combo_identity(self):
        raw = (b'<allm version="(0,0)"><TutorialInfos type="array"><item type="Apple::Sdb::TutorialInfo">'
               b'<Id type="wstring" value="OwnedTutorial"/><CompleteConditions type="array">'
               b'<item type="Apple::Sdb::TutorialInfo::Condition"><ComboInfos type="associative_array">'
               b'<item type="pair"><key type="wstring" value=""/>'
               b'<value type="Apple::Sdb::TutorialInfo::Condition::ComboInfo">'
               b'<Id type="wstring" value=""/><Time type="float" value=""/></value>'
               b'</item></ComboInfos></item></CompleteConditions></item></TutorialInfos></allm>')
        with patch.object(pins, "TUTORIAL_SOURCE", sha256(raw).hexdigest()), \
                patch.object(pins, "PROVEN_TUTORIAL_OWNERS", {"OwnedTutorial"}):
            binary = compile_xml_bytes(raw)
            explicit = raw.replace(b'<Time type="float" value=""/>', b'<Time type="float" value="0"/>')
            self.assertEqual(binary, compile_xml_bytes(explicit))
            verify_bytes(raw, binary, is_action=False)
            with TemporaryDirectory() as folder:
                src, dst = Path(folder) / "raw.xml", Path(folder) / "cache.bin"
                src.write_bytes(raw.replace(b'<key type="wstring" value=""/>',
                                            b'<key type="wstring" value="OTHER"/>'))
                dst.write_bytes(b"verified previous cache")
                self.assertEqual(compile_job((src, dst))["status"], "failed")
                self.assertEqual(dst.read_bytes(), b"verified previous cache")


if __name__ == "__main__":
    unittest.main()
