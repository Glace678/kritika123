# 【职责】自制闭合地板的TSV/JSON往返、声明边界与实际CLI核对。
# 【输入输出】自建三格地图→合法线路或严格拒绝，完全不使用商业地图和原版客户端。
# 【不变量】保护门不被打开；错误摘要、重复行和已有输出不得进入有效发布。
# 【复核】只验证本地自制工具，不代表原版移动、门禁或副本实测。
import hashlib
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

from zenith_explore_layout import INPUT, VERSION, decode_tabs, encode_tabs, projected, route


def digest(raw):
    return hashlib.sha256(raw).hexdigest()


def floor():
    return dict(version=INPUT, stage="Owned", sector="Room", width=3, height=1, stepMm=1000,
                originMm=[0, 0], cells=[dict(id=i, floorMm=0) for i in range(3)],
                walls=[dict(id="Closed", edge=[1, 2], role="gate")], trunk=0)


class OwnedLayoutParser(unittest.TestCase):
    def test_canonical_roundtrip_and_closed_gate(self):
        data = projected(floor(), "1" * 64, True)
        raw = encode_tabs(data)
        decoded = decode_tabs(raw)
        self.assertEqual(encode_tabs(decoded), raw)
        self.assertEqual(decoded, json.loads(json.dumps(data)))
        self.assertEqual(route(decoded, "Owned", "Room", 0, 1), [0, 1])
        self.assertEqual(route(decoded, "Owned", "Room", 0, 2), [])
        self.assertEqual(decoded["removed"], [])
        for bad in (
            raw + b"unknown\t1\n", raw + b"removed\tA\tB\n",
            raw.replace(b"cell\t1\t0\n", b"cell\t0\t0\n"),
        ):
            with self.assertRaises(ValueError):
                decode_tabs(bad)

    def test_actual_compile_cli_preserves_existing_output(self):
        script = Path(__file__).resolve().parent / "zenith_explore_layout.py"
        with TemporaryDirectory() as name:
            root = Path(name)
            source = root / "owned.json"
            raw = json.dumps(floor(), separators=(",", ":")).encode()
            source.write_bytes(raw)
            data = projected(floor(), digest(raw), False)
            for fmt in ("tsv", "json"):
                target = root / ("result." + fmt)
                cmd = [sys.executable, script, "compile", "--input", source, "--sha256", digest(raw),
                       "--format", fmt, "--output", target]
                first = subprocess.run(cmd, capture_output=True)
                self.assertEqual(first.returncode, 0, first.stderr)
                expected = encode_tabs(data) if fmt == "tsv" else (
                    json.dumps(data, separators=(",", ":"), sort_keys=True) + "\n").encode()
                self.assertEqual(target.read_bytes(), expected)
                self.assertEqual(json.loads(first.stdout)["sha256"], digest(expected))
                repeat = subprocess.run(cmd, capture_output=True)
                self.assertEqual(repeat.returncode, 2)
                self.assertEqual(target.read_bytes(), expected)
            self.assertEqual(source.read_bytes(), raw)


if __name__ == "__main__":
    unittest.main()
