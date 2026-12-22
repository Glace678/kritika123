"""【职责】对照发货档位、生成器与硬件矩阵的前后台限帧。
【上游】已有十二份 XML 和登记过的配置目录。
【不变量】原档案不改，仿真不等于实机设备跑分。
【复核】在客户端运行本文件。
"""

import json
import unittest
from pathlib import Path
from xml.etree import ElementTree as ET

from p9_profile_builder import PROFILES, specify_eco

ROOT = Path(__file__).resolve().parents[1]
PROFILES_DIR = ROOT / "kritika_test" / "profiles"


def rates(root):
    tags = ("ForegroundMaxFrameRate", "BackgroundMaxFrameRate")
    return tuple(int(root.find("Option/" + tag).get("value")) for tag in tags)


class ShippedProfileRates(unittest.TestCase):
    def test_generated_and_advertised_rates_match_shipped_xml(self):
        template = (PROFILES_DIR / "p6/handheld-60hz-eco.xml").read_bytes()
        catalog = json.loads((ROOT / "docs/ENGINE_CONFIG_CATALOG.json").read_text("utf-8-sig"))
        plans = json.loads((PROFILES_DIR / "p9/hardware-matrix.json").read_text("utf8"))
        self.assertEqual(set(plans), set(PROFILES))
        for name, values in PROFILES.items():
            with self.subTest(profile=name):
                shipped = rates(ET.parse(PROFILES_DIR / "p9" / (name + ".xml")).getroot())
                generated = rates(ET.fromstring(specify_eco(template, catalog, name, values)))
                self.assertEqual(generated, shipped)
                self.assertEqual((plans[name]["foreground"], plans[name]["background"]), shipped)


if __name__ == "__main__":
    unittest.main()
