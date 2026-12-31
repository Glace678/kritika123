# 【职责】验证原生已证弹体比例三分量的定点词法修复与原SHA边界。
# 【上下游】实际编译器、独立回读和原生比例修复表；自有合成最小字段测试。
# 【不变量】只追加已证原三分量末尾分隔符；原文变化和额外或空缺分量仍拒绝。
# 【修改指南】实际原版原生三分量与有效控制的外部证据必须另行核对。
from hashlib import sha256
from pathlib import Path
import sys
import unittest
from tempfile import TemporaryDirectory
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "kritika_test/tools"))
from compile_sbf4 import compile_job, compile_xml_bytes
from sbf4_native_projectile_speed import PROVEN_SCALE_CLOSINGS
from sbf4_roundtrip_verify import verify_bytes


def sample(scale):
    return ('<allm version="(0,0)"><Projectile type="array"><item type="Apple::Sdb::Projectile">'
            '<Id type="wstring" value="OwnedFog"/><Scale type="float3" value="' + scale +
            '"/></item></Projectile></allm>').encode()


class ProjectileScalePins(unittest.TestCase):
    def test_only_exact_hash_and_original_three_components(self):
        raw = sample("(9, 1.7, 9")
        with patch.dict(PROVEN_SCALE_CLOSINGS, {sha256(raw).hexdigest(): {"OwnedFog": "(9, 1.7, 9"}}):
            binary = compile_xml_bytes(raw)
            self.assertEqual(binary, compile_xml_bytes(sample("(9, 1.7, 9)")))
            verify_bytes(raw, binary, is_action=False)
            with TemporaryDirectory() as folder:
                src, dst = Path(folder) / "source.xml", Path(folder) / "cache.bin"
                for invalid in (raw.replace(b"</allm>", b"<!--different--></allm>"),
                                sample("(9,,9,9)"), sample("(9,1,7,9)")):
                    src.write_bytes(invalid)
                    dst.write_bytes(b"verified cache")
                    self.assertEqual(compile_job((src, dst))["status"], "failed")
                    self.assertEqual(dst.read_bytes(), b"verified cache")


if __name__ == "__main__":
    unittest.main()
