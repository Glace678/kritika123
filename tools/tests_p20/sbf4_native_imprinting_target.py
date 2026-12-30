# 【职责】只测试确证原生目标条件计数的源/拥有者边界。
# 【上下游】自有最小XML，真实SBF4与独立读回。
# 【不变量】变更源SHA或目标位置时拒绝空数值，不影响旧输出。
# 【修改指南】真实269对照与唯一目标另存原生证据，不凭测试推广默认值。
from hashlib import sha256
from pathlib import Path
import sys
import unittest
from tempfile import TemporaryDirectory
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "kritika_test/tools"))
from compile_sbf4 import compile_job, compile_xml_bytes
import sbf4_native_imprinting_target as pins
from sbf4_roundtrip_verify import verify_bytes


class ImprintingTargetPins(unittest.TestCase):
    def test_exact_source_target_identity(self):
        raw = (b'<allm version="(0,0)"><EventOptionInfo type="array"><item type="Apple::Sdb::EventOptionInfo">'
               b'<Id type="wstring" value="OwnedEvent"/>'
               b'<Condition type="Apple::Sdb::EventOptionInfo::ConditionInfo">'
               b'<TargetCondition type="Apple::Sdb::EventOptionInfo::ConditionInfo::TargetConditionInfo">'
               b'<TargetType type="TargetType" value="SELF"/><TargetCount type="int" value=""/>'
               b'<DistanceCondition type="SortType" value="ASCENDING"/><OnlyHitTarget type="bool" value="false"/>'
               b'</TargetCondition></Condition></item></EventOptionInfo></allm>')
        with patch.object(pins, "IMPRINTING_SOURCE", sha256(raw).hexdigest()), \
                patch.object(pins, "IMPRINTING_OWNER", "OwnedEvent"):
            binary = compile_xml_bytes(raw)
            explicit = raw.replace(b'<TargetCount type="int" value=""/>', b'<TargetCount type="int" value="0"/>')
            self.assertEqual(binary, compile_xml_bytes(explicit))
            verify_bytes(raw, binary, is_action=False)
            with TemporaryDirectory() as folder:
                src, dst = Path(folder) / "raw.xml", Path(folder) / "cache.bin"
                src.write_bytes(raw.replace(b'value="SELF"', b'value="ENEMY"'))
                dst.write_bytes(b"verified previous cache")
                self.assertEqual(compile_job((src, dst))["status"], "failed")
                self.assertEqual(dst.read_bytes(), b"verified previous cache")


if __name__ == "__main__":
    unittest.main()
