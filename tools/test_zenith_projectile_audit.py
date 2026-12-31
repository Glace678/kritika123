# 【模块职责】核实原生投射静态字段与部署静态投影的普通对账计数。
# 【上游入口与下游输出】用真实内存 SQLite 行调用 project；包括缺项、错误和未匹配记录。
# 【线程模型与不变量】每个字段都只计一次，未知字段不变成成功的数值断言。
# 【安全修改指南】字段顺序与原 COLUMNS 一致，不弱化已有类型与缺项区别。
from contextlib import closing
import sqlite3
import unittest

from zenith_projectile_audit import COLUMNS, project


class ProjectionTests(unittest.TestCase):
    def test_missing_malformed_and_different_fields_are_independent(self):
        native = ("SPHERE", (3.0,), 0., 1., .25, 2, 10, "group", "action",
                  (1., 1., 1.), "NONE", 0., 1.)
        good = ["SPHERE", "3.0", "0", "1", ".25", "2", "10", "group", "action",
                "(1,1,1)", "NONE", "0", "1"]
        bad = good.copy()
        bad[1], bad[2], bad[3] = "2.0", "bad", None
        partial = good.copy()
        partial[11] = None
        archive = dict.fromkeys(("match", "bad", "partial", "archive-only"), native)
        rows = [("match", *good), ("bad", *bad), ("partial", *partial), ("projection-only", *good)]
        with closing(sqlite3.connect(":memory:")) as db:
            db.execute("CREATE TABLE Projectile(row_id INTEGER PRIMARY KEY, Id TEXT," +
                       ",".join(name + " TEXT" for name in COLUMNS) + ")")
            fields = ",".join("?" for _ in range(1 + len(COLUMNS)))
            db.executemany("INSERT INTO Projectile(Id," + ",".join(COLUMNS) + ") VALUES(" +
                           fields + ")", rows)
            report = project(db, archive)
        self.assertEqual(report["counts"], dict(source_rows=4, agree_on_present_fields=2,
                                               different=1, without_peer=1, archive_without_peer=1))
        self.assertEqual(report["differences"], {"Collision_Value": 1, "Speed_malformed": 1})
        self.assertEqual(report["unavailable"], {"Duration": 1, "FreezeInfo_Duration": 1})
        expected = dict.fromkeys(COLUMNS, 3)
        expected.update(Duration=2, FreezeInfo_Duration=2)
        self.assertEqual(report["observed"], expected)


if __name__ == "__main__":
    unittest.main()
