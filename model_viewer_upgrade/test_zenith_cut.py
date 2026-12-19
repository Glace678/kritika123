"""【模块职责】复核自制 FE126 带孔夹具、默认禁用和已知原生半体几何。
【上游入口与下游输出】普通 unittest 可运行；浏览器复用同一数据与独立边/体积检查。
【线程模型与不变量】无旧证物、无真实资产、无监听；所有夹具从现有原生测试定义构建。
【安全修改指南】批准摘要必须在解析之前检查；测试不能把可见窗口等同原版游戏。
"""
from collections import Counter
from hashlib import sha256
from itertools import chain
from io import BytesIO
import math
from pathlib import Path
from struct import pack
import sys
import unittest
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tools"))
sys.path.insert(0, str(ROOT / "tools/zenith_physics_tests"))

from kritika_skin_addon import MAGIC, SECTION
from mesh_fixtures import prism
from slice_oracle import require, topology, triple, volume
from zenith_cut import Service, approved_mesh, bounded_body, checked_plane, configure


FIXTURE_SHA = "1fd7dbe1fa848323070ada1d74ad589729ef4c507dac79229edb1e255e5609b9"


def stream(code, rows):
    values = list(chain.from_iterable(rows))
    return SECTION + pack(f"<{len(values)}{code}", *values)


def authored(opened=False):
    source = prism(16, True)
    label = "原创非凸带孔截面"
    if opened:
        label = "原创开口反例"
    encoded = label.encode("utf-16le")
    head = pack("<I", MAGIC) + bytes(52) + pack("<I", len(encoded)) + encoded
    points, faces = source["positions"], source["triangles"]
    if opened:
        faces = faces[:-1]
    flags = pack("<9I", len(points), 3 * len(faces), 0, 1, 1, 0, 1, 0, 0)
    attrs = stream("f", points) + stream("f", source["normals"]) + stream("f", source["uv"])
    return head + flags + stream("H", faces) + attrs


def directed_rim(faces):
    count = Counter(edge for tri in faces for edge in zip(tri, tri[1:] + tri[:1], strict=True))
    require(all(value == 1 for value in count.values()), "same-directed cap edge")
    return {(a, b) for a, b in count if (b, a) not in count}


def loop_areas(rim, points, plane):
    successor = dict(rim)
    require(len(successor) == len(rim) == len(set(successor.values())), "branching rim")
    areas = []
    while successor:
        start = min(successor)
        current, area, length = start, 0., 0
        while current in successor:
            nxt = successor.pop(current)
            area += triple(plane[:3], points[current], points[nxt])
            length += 1
            current = nxt
        require(current == start and length >= 3 and area != 0, "open or collapsed cap rim")
        areas.append(area)
    return areas


def orientation(tri, points, normal):
    a, b, c = [points[i] for i in tri]
    return triple(normal, [v - u for u, v in zip(a, b, strict=True)],
                  [v - u for u, v in zip(a, c, strict=True)])


def verify_half(half, plane, sign):
    points, triangles, begin = half["positions"], half["triangles"], half["capBegin"]
    require(topology(triangles)["wrong_direction"] == 0 and begin > 0, "open native half")
    cap = triangles[begin:]
    require(cap and all(orientation(tri, points, plane[:3]) * sign > 0 for tri in cap), "wrong cap winding")
    rim = directed_rim(cap)
    require(rim == {(b, a) for a, b in directed_rim(triangles[:begin])}, "unmatched side/cap rim")
    areas = [area * sign for area in loop_areas(rim, points, plane)]
    require(len(areas) == half["loops"] and sum(area < 0 for area in areas) == half["holes"], "wrong cap holes")
    for index in {index for tri in cap for index in tri}:
        require(abs(math.fsum(a * b for a, b in zip(points[index], plane[:3], strict=True)) - plane[3]) < 1.e-10,
                "cap left its plane")
    signature = sorted(tuple(sorted(tuple(points[i]) for i in tri)) for tri in cap)
    actual = volume(half)
    require(actual > 0, "native half volume is not positive")
    return signature, actual, 3 * len(triangles)


def verify_output(original, halves, plane):
    lower, upper = halves
    a, first, count_a = verify_half(lower, plane, 1)
    b, second, count_b = verify_half(upper, plane, -1)
    require(a == b, "cap seam differs between sides")
    drift = abs((first + second) / volume(original) - 1.)
    require(drift < 1.e-6, "native volume conservation")
    return dict(drift=drift, edges=count_a + count_b, loops=lower["loops"], holes=lower["holes"])


class CutTests(unittest.TestCase):
    def test_real_asset_has_closed_or_open_topology(self):
        blob = authored()
        self.assertEqual(sha256(blob).hexdigest(), FIXTURE_SHA)
        closed = approved_mesh(blob)
        self.assertEqual(closed["triangles"], prism(16, True)["triangles"])
        self.assertEqual(topology(closed["triangles"])["wrong_direction"], 0)
        self.assertEqual(topology(approved_mesh(authored(True))["triangles"])["open"], 3)

    def test_default_loads_nothing(self):
        with patch("zenith_cut.activate_library", side_effect=AssertionError):
            self.assertIsNone(configure())
            with self.assertRaises(ValueError):
                configure(Path("unused"), "0" * 64)

    def test_approval_before_parse(self):
        service = Service(None, None, "0" * 64, frozenset({"1" * 64}))
        with patch("zenith_cut.approved_mesh", side_effect=AssertionError):
            with self.assertRaises(PermissionError):
                service.result(authored(), [0., 0., 1., 0.])

    def test_upload_consumes_only_declared_bytes(self):
        request = Mock()
        request.connection.gettimeout.return_value = None
        request.rfile = BytesIO(b"abcdnot-this-body")
        self.assertEqual(bounded_body(request, 4), b"abcd")
        self.assertEqual(request.rfile.read(), b"not-this-body")
        request.connection.settimeout.assert_called()
        self.assertEqual(request.connection.settimeout.call_args.args, (None,))

    def test_bind_failure_closes_configured_cutter(self):
        import p9_workshop

        cutter = Mock()
        with patch("p9_workshop.WorkshopServer", side_effect=OSError("bind failed")):
            with self.assertRaises(OSError):
                p9_workshop.server(cut=cutter)
        cutter.close.assert_called_once_with()

    def test_plane_and_close(self):
        self.assertEqual(list(checked_plane([0., 0., 1., 0.])), [0., 0., 1., 0.])
        for row in ([0., 0., 0., 0.], [0., math.nan, 1., 0.], [1., 0., 0., 1001.]):
            with self.assertRaises(ValueError):
                checked_plane(row)
        closer = Mock()
        with patch("zenith_cut.os.close", closer):
            service = Service(None, 7, "0" * 64, frozenset())
            service.close()
            service.close()
        closer.assert_called_once_with(7)


if __name__ == "__main__":
    unittest.main()
