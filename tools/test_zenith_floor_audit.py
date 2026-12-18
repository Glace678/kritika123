# 【模块职责】用自制小样本锁住领域四个方向、目标过滤和不同等级同名增益的统计，不含任何商业资产。
# 【上游入口与下游输出】单测调用同一 XML 转换器与引用审计器；另有跨进程原表测试，两者不相互替代。
# 【线程模型与不变量】只在内存建立测试对象，不联网，不碰游戏存档，不假定所有施法来自玩家或宠物。
# 【安全修改指南（供人类与轻量 AI 阅读）】有歧义的孤立子项必须拒绝；合法的空退出列表不能被改作自动移除。
import unittest
import xml.etree.ElementTree as ET

from zenith_floor_audit import PHASES, reference_stats, xml_target


def sample():
    target = ET.Element("target")
    ET.SubElement(target, "TargetTeamType", value="ALLIANCE")
    ET.SubElement(target, "TargetObjectType", value="NPC")
    for rank, phase in enumerate(PHASES, 1):
        wrapper = ET.SubElement(target, phase)
        entry = ET.SubElement(wrapper, "item")
        ET.SubElement(entry, "Id", value="Example")
        ET.SubElement(entry, "Level", value=str(rank))
    return target


class FloorObservationTests(unittest.TestCase):
    def test_direction_and_scope(self):
        node = sample()
        condition = ET.SubElement(node, "TargetStatusCondition")
        ET.SubElement(condition, "StatusId", value="Condition")
        ET.SubElement(condition, "StatusValue", value="Value")
        ET.SubElement(condition, "ConditionCheckType", value="false")
        scope, phases = xml_target(node)
        self.assertEqual(("ALLIANCE", "NPC", "Condition", "Value", False), scope)
        self.assertEqual([1, 2, 3, 4], [phases[tag][0][1] for tag in PHASES])

    def test_implicit_scope_not_implicit_removal(self):
        node = sample()
        node.remove(node.find("RemoveOnEscape"))
        scope, phases = xml_target(node)
        self.assertEqual(("", "", False), scope[2:])
        self.assertTrue(phases["AddOnEnter"])
        self.assertEqual((), phases["RemoveOnEscape"])

    def test_unscoped_item_is_not_a_valid_transition(self):
        node = sample()
        ET.SubElement(node, "item")
        with self.assertRaises(ValueError):
            xml_target(node)

    def test_missing_rank_is_not_a_missing_status(self):
        row = xml_target(sample())
        floors = {"Room": ((row,), "")}
        by_level = reference_stats(floors, {"Example": ({}, {1: object()})})
        self.assertEqual(0, by_level["missing_buff_references"])
        self.assertEqual(3, by_level["missing_level_references"])
        absent = reference_stats(floors, {})
        self.assertEqual(1, absent["distinct_missing_buffs"])
        self.assertEqual(4, absent["missing_buff_references"])


if __name__ == "__main__":
    unittest.main()
