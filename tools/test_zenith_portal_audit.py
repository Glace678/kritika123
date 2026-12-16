# 【模块职责】核对完整过门审计分母，区分资源键、扇区、方向、静态不可判定状态。
# 【上游入口与下游输出】构造两个去向相同的门与一个反向门，并混入缺少预载计划的真实结构案例。
# 【线程模型与不变量】所有集合为单测私有对象，无时延推断，不对真实关卡逐项打补丁。
# 【安全修改指南（供人类与轻量 AI 阅读）】抽样、重复、未知长度、缺失地形和只缺演员必须有独立反例。

from unittest import TestCase, main

from zenith_portal_audit import key_digest, receipt
from zenith_portal_book import Need, PortalBook
from zenith_portal_chain import Door
from zenith_preload_schedule import Provision


class Audit(TestCase):
    def setUp(self):
        self.book = PortalBook(["stage"])
        self.book.routes = {"stage": {
            "A": [Door("x", "B", "p", 1, 2), Door("y", "B", "q", 7, 8)],
            "B": [Door("p", "A", "x", 3, 4)]}}
        self.book.requirements = {
            ("stage", "A"): Need("a", frozenset({"a"}), 0),
            ("stage", "B"): Need("b", frozenset({"b", "b.mesh"}), 0)}
        self.plans = {"stage": Provision(entry={"a"}, maps={"a", "b"})}
        self.sizes = {"a": 4, "b": 2, "b.mesh": 5}

    def count(self, keys):
        return receipt(self.book, self.plans, keys, self.sizes)

    def test_repeated_destinations_not_repeated_bytes(self):
        result = self.count({"a", "b"})
        self.assertEqual(result["missing_directions_by_key_sha256"], {key_digest("b.mesh"): 2})
        self.assertEqual(result["missing_types"][".mesh"]["distinct"], 1)
        self.assertEqual(result["missing"]["known_bytes"], 5)
        self.assertEqual(result["totals"]["terrain"], 3)
        self.assertEqual(result["totals"]["declared_keys"], 1)
        self.assertEqual(result["totals"]["all_known_and_bound"], 1)
        self.assertFalse(result["all_directed_demand_present"])

    def test_missing_terrain_and_sizes(self):
        self.sizes["b"] = None
        result = self.count({"b.mesh"})
        self.assertEqual(result["missing"]["unknown_size"], 1)
        self.assertEqual(result["missing_birth_terrain"]["known_bytes"], 4)
        self.assertEqual(result["totals"]["terrain"], 0)

    def test_known_is_not_bound(self):
        self.book.requirements["stage", "A"] = Need("a", frozenset({"a"}), 1)
        result = self.count(set(self.sizes))
        self.assertEqual(result["missing"]["distinct"], 0)
        self.assertEqual(result["totals"]["declared_keys"], 3)
        self.assertEqual(result["totals"]["unresolved"], 1)
        self.assertFalse(result["all_directed_demand_present"])

    def test_unsupported_stage_retained(self):
        self.book.routes["another"] = {"Z": [Door("x", "Y", "e", 1, 1)], "Y": []}
        result = self.count(set(self.sizes))
        self.assertEqual(result["totals"]["directed"], 4)
        self.assertEqual(result["totals"]["planned"], 3)
        self.assertEqual(result["stages"]["another"]["unmatched"], 1)
        self.assertFalse(result["all_directed_demand_present"])

    def test_same_size_substitution_changes_binding(self):
        original = self.count(set(self.sizes))
        self.book.requirements["stage", "B"] = Need("b", frozenset({"b", "c.mesh"}), 0)
        swapped = self.count({"a", "b", "c.mesh"})
        self.assertEqual(original["totals"], swapped["totals"])
        self.assertNotEqual(original["binding_sha256"], swapped["binding_sha256"])

    def test_empty_and_malformed(self):
        with self.assertRaises(ValueError):
            receipt(self.book, {}, set(self.sizes), self.sizes)
        self.book.requirements["stage", "A"] = Need("a", frozenset(), 0)
        with self.assertRaises(ValueError):
            self.count(set())

    def test_count_reasons_but_not_double_count_destinations(self):
        from collections import Counter
        self.book.collect("stage", "A", "a", set(), set(), Counter())
        affects = Counter(missing_initial=2, unmapped_waves=1)
        self.book.collect("stage", "B", "b", {"b.mesh"}, set(), affects)
        self.book.expand("stage", None, self.sizes)
        result = self.count(set(self.sizes))
        self.assertEqual(result["totals"]["unresolved"], 2)
        chart = result["binding_failure_reasons"]
        self.assertEqual(chart["affected_destinations"], 1)
        self.assertEqual(chart["directions_by_reason"]["missing_initial"], 2)
        self.assertEqual(chart["references_per_direction_summed"]["missing_initial"], 4)
        self.assertEqual(chart["directions_by_reason"]["unmapped_waves"], 2)
        self.assertEqual(chart["directions_by_reason"]["missing_actor_input"], 2)
        self.assertEqual(self.book.requirements["stage", "A"].causes, ())
        self.assertFalse(result["all_directed_demand_present"])

    def test_inconsistent_diagnostic_fails(self):
        self.book.requirements["stage", "A"] = Need("a", frozenset({"a"}), 2, (("missing_initial", 1),))
        with self.assertRaises(ValueError):
            self.count(set(self.sizes))

    def test_full_still_not_gameplay(self):
        result = self.count(set(self.sizes))
        self.assertTrue(result["all_directed_demand_present"])
        self.assertFalse(result["formal_acceptance"])
        self.assertEqual(result["known_demand"]["known_bytes"], 11)


if __name__ == "__main__":
    main()
