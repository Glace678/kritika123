# 【模块职责】用不含原始素材的微型技能表验证等级覆盖、声明对账和动作关联检查。
# 【上游入口与下游输出】unittest 调用客户端离线校验器；独立写明字段次序，任何异常直接失败。
# 【线程模型与不变量】内存测试，每例重建对象，既不访问玩家数据也不替代真实归档审计。
# 【安全修改指南（供人类与轻量 AI 阅读）】禁止将标题相同、同名异职业或未知尾部混作数值一致。
from __future__ import annotations

import sqlite3
import struct
import sys
import unittest
from tempfile import TemporaryDirectory
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from zenith_skill_archive import ActionLookup, record, signed_key
from zenith_skill_parity import class_coverage, compare, cross_source, override_flags


def wide(value):
    content = (value + "\0").encode("utf-16le")
    return struct.pack("<I", len(content) // 2) + content


def sample(level=2, name="Sample"):
    name_field = wide(name) + wide("Skill.Label")
    attrs = bytes.fromhex("00ffff7f7f") + wide("") + wide("SLASH")
    kind = bytes.fromhex("010000000000") + wide("ACTIVE") + bytes(23)
    levels = struct.pack("<8I", 3, 3, 1, 25, 2, 0, 0, 3)
    costs = struct.pack("<6f", .125, 0, 0, 0, 0, 7)
    hits = struct.pack("<5I", 180, 30, 3, 0, 2)
    point1 = struct.pack("<IIifiIIf", 1, 1, 0, .125, 180, 0, 0, 7)
    point2 = struct.pack("<IIifiIIf", level, level, 0, .125, 212, 0, 0, 7)
    actions = bytes(8) + wide("Start") + struct.pack("<I", 2) + wide("Start") + wide("End")
    return name_field + attrs + kind + levels + costs + hits + point1 + point2 + actions + b"tail"


class SkillEvidenceTests(unittest.TestCase):
    def test_class_coverage_keeps_each_source_and_owner_distinct(self):
        name, _, entry = record(signed_key("Sample"), sample())
        declared = {name: (entry.skill, "Skill/One.xml", ("", "SLASH"), 0)}
        with TemporaryDirectory() as folder:
            path = Path(folder)
            db = sqlite3.connect(path / "ActionList.db")
            try:
                db.execute("CREATE TABLE ActionList (Hash INTEGER, ClassId TEXT, SerializedBinary BLOB)")
                db.executemany("INSERT INTO ActionList VALUES (?, ?, ?)", [
                    (signed_key("OneStart"), "One", wide("Start")),
                    (signed_key("OneEnd"), "One", wide("End")),
                    (signed_key("TwoStart"), "Wrong", wide("Start")),
                ])
                db.commit()
            finally:
                db.close()
            result = class_coverage(path, [(1, "One", name), (2, "Two", name)],
                                    declared, {name: entry}, {name}, {name: ()})
        counts = result["total"]
        self.assertEqual(counts["links"], 2)
        self.assertEqual(counts["contacts"], 2)
        self.assertEqual(counts["same_header_and_actions"], 2)
        for kind in ("xml", "archive"):
            self.assertEqual(counts[kind + "_starts_bound"], 1)
            self.assertEqual(counts[kind + "_references"], 4)
            self.assertEqual(counts[kind + "_references_bound"], 2)
        self.assertEqual(result["unique_action_lookups"], 4)
        self.assertEqual(result["unique_action_hits"], 2)

    def test_structured_prefix_and_remainder(self):
        key, kind, entry = record(signed_key("Sample"), sample())
        self.assertEqual((key, kind, entry.tail), ("Sample", "ACTIVE", 4))
        self.assertEqual(entry.skill.detail, (3, 25, .125, 7, 180, 30, 3))
        self.assertEqual(entry.skill.actions, ("Start", "End"))
        self.assertIn("nonlinear_or_override_rate", override_flags(entry))

    def test_float32_projection(self):
        rounded = struct.unpack("<f", struct.pack("<f", .15))[0]
        raw = (3, 25, .15, 7, 180, 30, 3)
        equal = (3, 25, rounded, 7, 180, 30, 3)
        self.assertEqual(compare(raw, equal), ())
        self.assertEqual(compare(raw, equal[:-1] + (4,)), ("AttackNum",))

    def test_level_order(self):
        with self.assertRaises(ValueError):
            record(signed_key("Sample"), sample(1))
        _, _, high = record(signed_key("Sample"), sample(4))
        self.assertIn("level_above_header_max", override_flags(high))

    def test_wrong_row_tag(self):
        with self.assertRaises(ValueError):
            record(signed_key("Else"), sample())

    def test_additional_active_row_is_not_an_alias(self):
        key, _, entry = record(signed_key("Sample"), sample())
        direct = {key: (entry.skill, "Skill/One.xml", ("", "SLASH"), 0)}
        name, _, other = record(signed_key("Extra"), sample(name="Extra"))
        result, delta = cross_source(direct, {name: "PASSIVE"}, {key: entry, name: other})
        self.assertEqual(result["same_header_and_actions"], 1)
        self.assertEqual(list(result["extra_binary_active"].values()), ["PASSIVE"])
        self.assertEqual(delta, {key: ()})

    def test_group_and_text_both_required(self):
        db = sqlite3.connect(":memory:")
        self.addCleanup(db.close)
        db.execute("CREATE TABLE ActionList (Hash INTEGER, ClassId TEXT, SerializedBinary BLOB)")
        db.executemany("INSERT INTO ActionList VALUES (?, ?, ?)", [
            (signed_key("OneStart"), "One", wide("Start")),
            (signed_key("TwoStart"), "Two", wide("Another")),
        ])
        lookup = ActionLookup(db)
        self.assertTrue(lookup.resolves("One", "Start"))
        self.assertFalse(lookup.resolves("Two", "Start"))
        self.assertFalse(lookup.resolves("Three", "Start"))

    def test_exact_native_class_id_not_only_hash_and_action_text(self):
        db = sqlite3.connect(":memory:")
        self.addCleanup(db.close)
        db.execute("CREATE TABLE ActionList (Hash INTEGER, ClassId TEXT, SerializedBinary BLOB)")
        db.executemany("INSERT INTO ActionList VALUES (?, ?, ?)", [
            (signed_key("RequestedStart"), "DifferentClass", wide("Start")),
            (signed_key("DuplicateStart"), "Duplicate", wide("Start")),
            (signed_key("DuplicateStart"), "Duplicate", wide("Start")),
        ])
        lookup = ActionLookup(db)
        self.assertFalse(lookup.resolves("Requested", "Start"))
        self.assertFalse(lookup.resolves("Duplicate", "Start"))
        self.assertFalse(lookup.resolves("Requested", ""))


if __name__ == "__main__":
    unittest.main()
