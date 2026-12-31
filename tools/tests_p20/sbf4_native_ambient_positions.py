# 【职责】核实精确原生环境坐标恢复和不同源拒绝，不扩展其他数值语法。
# 【上下游】共用SBF4解析与独立float3编码；原件完整持久回读另验。
# 【不变量】仅固定源错字符，未知源和事件位置变化必须保持拒绝。
# 【复核】直接运行本测试；不宣称原版游戏运行。
from collections import Counter
from hashlib import sha256
from pathlib import Path
import struct
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "kritika_test/tools"))
import sbf4_native_ambient_positions as ambient
from sbf4_schema import parse_xml, number_field


class ExactAmbientPosition(unittest.TestCase):
    def test_exact_source_only(self):
        raw = b'''<allm version="(0,0)"><Stage type="array"><item>
          <Id type="wstring" value="StageOwned"/>
          <AmbientSoundEvents type="associative_array"><item type="pair">
            <key type="wstring" value="Sector01"/><value type="array"><item>
              <EventId type="wstring" value="AmbienceOwned"/>
              <Position type="float3" value="(130.83, 1.0, 124.70s)"/>
            </item></value></item></AmbientSoundEvents></item></Stage></allm>'''
        row = ("Sector01", 0, "AmbienceOwned",
               "(130.83, 1.0, 124.70s)", "(130.83, 1.0, 124.70)")
        lookup = {sha256(raw).hexdigest(): ("StageOwned", (row,))}
        path = "./Stage/item/AmbientSoundEvents/item/value/item/Position"
        counts = Counter()
        with patch.dict(ambient.TARGETS, lookup, clear=True):
            root = parse_xml(raw, numeric_normalizations=counts)
            fmt, values = number_field("float3", root.find(path).get("value"))
            self.assertEqual(struct.pack("<" + fmt, *values).hex(), "7bd402430000803f6666f942")
            self.assertEqual(counts["native_ambient_position_suffix"], 1)
            self.assertEqual(parse_xml(raw + b" ").find(path).get("value"), row[3])
        altered = raw.replace(b"AmbienceOwned", b"OtherAmbience")
        shifted = {sha256(altered).hexdigest(): ("StageOwned", (row,))}
        with patch.dict(ambient.TARGETS, shifted, clear=True):
            with self.assertRaisesRegex(ValueError, "ambient event changed"):
                parse_xml(altered)


if __name__ == "__main__":
    unittest.main()
