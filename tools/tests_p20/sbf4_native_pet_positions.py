# 【职责】将确证的宠物位置分隔符修复锁在确切原文及唯一类键。
# 【上下游】实际SBF4编译和独立读回；自有最小XML。
# 【不变量】同名但不同源SHA、缺失类键及重复拥有者均不得误修。
# 【修改指南】本测试不证明原始宠物坐标，真实原生证据另行固定。
from hashlib import sha256
from pathlib import Path
import sys
import unittest
from tempfile import TemporaryDirectory
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "kritika_test/tools"))
from compile_sbf4 import compile_job, compile_xml_bytes
import sbf4_native_pet_positions as pins
from sbf4_roundtrip_verify import verify_bytes


class PetPositionPins(unittest.TestCase):
    def test_exact_source_and_map_key(self):
        raw = (b'<allm version="(0,0)"><PetInfos type="array"><item type="Apple::Sdb::PetInfo">'
               b'<Id type="wstring" value="Owned"/><SelectPlayerPositions type="associative_array">'
               b'<item type="pair"><key type="wstring" value="ARCHITECT"/>'
               b'<value type="float3" value="(-0.6, 0.1, 1.5))"/></item>'
               b'</SelectPlayerPositions></item></PetInfos></allm>')
        proof = ("ARCHITECT", "(-0.6, 0.1, 1.5))", "(-0.6, 0.1, 1.5)")
        with patch.object(pins, "PET_SOURCE", sha256(raw).hexdigest()), \
                patch.object(pins, "PROVEN_POSITIONS", {"Owned": proof}):
            binary = compile_xml_bytes(raw)
            self.assertEqual(binary, compile_xml_bytes(raw.replace(b"1.5))", b"1.5)")))
            verify_bytes(raw, binary, is_action=False)
            with TemporaryDirectory() as folder:
                src, dst = Path(folder) / "raw.xml", Path(folder) / "cache.bin"
                src.write_bytes(raw.replace(b"ARCHITECT", b"OTHER"))
                dst.write_bytes(b"verified cache")
                self.assertEqual(compile_job((src, dst))["status"], "failed")
                self.assertEqual(dst.read_bytes(), b"verified cache")


if __name__ == "__main__":
    unittest.main()
