"""【职责】验证自有作者图的路线根、展示限额、原始顺序和失败拒绝。
【输入输出】普通合成有向梯度与小地板 → 原路线与标记；不加载原版地图。
【不变量】保留所有跨根总数；超出可见限额只省略展示，不移除图边。
【复核】实际本机工坊 HTTP 路由另跑，不冒充原版客户端移动。
"""
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "model_viewer_upgrade"))
from zenith_author_walk import descent, separatrices, topology_marks
from zenith_explore_layout import Floor, INPUT


def authored_ladder(length):
    # Two genuine directed chains. Rungs are ordinary bidirectional walk edges
    # but not gradient transitions; every critical rung reaches distinct roots.
    following = {}
    graph = {}
    for row in range(2):
        for column in range(length):
            cell = row * length + column
            graph[cell] = {cell + length if row == 0 else cell - length}
            if column:
                following[cell] = cell - 1
                graph[cell].add(cell - 1)
            if column + 1 < length:
                graph[cell].add(cell + 1)
    return [(column, column + length) for column in range(length)], following, {0, length}, graph


class AuthorWalkRoutes(unittest.TestCase):
    def test_distinct_roots_and_caps(self):
        saddles, following, roots, graph = authored_ladder(500)
        saddles.reverse()
        expected = []
        points = 0
        for left, right in saddles:
            branches = descent(left, following), descent(right, following)
            take = sum(map(len, branches))
            if len(expected) < 16 and points + take <= 3072:
                expected.append(dict(edge=(left, right), branches=branches, roots=(0, 500)))
                points += take
        self.assertEqual(separatrices(saddles, following, roots, graph),
                         dict(edges=expected, total=500))
        self.assertLessEqual(points, 3072)
        self.assertGreater(len(expected), 0)

    def test_same_root_and_invalid_edges(self):
        following = {1: 0, 2: 1}
        graph = {0: {1}, 1: {0, 2}, 2: {1}}
        self.assertEqual(separatrices([(0, 1), (1, 2)], following, {0}, graph),
                         dict(edges=[], total=0))
        with self.assertRaisesRegex(ValueError, "Critical edge"):
            separatrices([(0, 2)], following, {0}, graph)
        with self.assertRaisesRegex(ValueError, "did not reach"):
            separatrices([(0, 1)], following, {2}, graph)

    def test_drop_mark_order(self):
        floor = Floor(dict(version=INPUT, width=2, height=2, stepMm=1000, originMm=[0, 0],
                           cells=[dict(id=0, floorMm=0), dict(id=1, floorMm=0),
                                  dict(id=2, floorMm=800), dict(id=3, floorMm=0)]))
        source = dict(walls=[dict(id="Closed", edge=[0, 1], role="gate")])
        graph = {0: set(), 1: {3}, 2: set(), 3: {1}}
        self.assertEqual(topology_marks(floor, graph, source), [
            dict(edge=(0, 1), role="gate", opened=False),
            dict(edge=(0, 2), role="drop", opened=False),
            dict(edge=(2, 3), role="drop", opened=False)])


if __name__ == "__main__":
    unittest.main()
