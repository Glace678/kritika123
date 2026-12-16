# 【模块职责】用两扇区场景与真实本地缓存检验启动优先、缺口明示和恢复拒绝。
# 【上游入口与下游输出】入口使用原生层级路由与 CHD 的打包、读取接口；测试素材为临时生成字节。
# 【线程模型与不变量】互不共享缓存，不在失败时回退至未验证来源。
# 【安全修改指南（供人类与轻量 AI 阅读）】需同时复测原版 180 行与同源 StageList，单测不等价于实机加载。

import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from zenith_preload_class import examine, merge_profile
from zenith_preload_cache_plan import output_folder, subset
from zenith_preload_sdb import padded, write_element
from zenith_preload_ahead import cached_files, run_order
from zenith_preload_schedule import capacities, route, token
from zenith_preload_sdb import EMPTY, Sector

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
try:
    from kritika_client_toolkit.fast_streaming.chd_pack import ResourceCache, stage_pack
finally:
    sys.path.pop(0)


def sector_links(map_key, first, wave):
    return dict(map=token(map_key), initial={token(first): 2}, absent_initial={token("unknown"): 1},
                waves={token(wave): 3}, absent_waves={})


def example():
    maps = {
        "entry": sector_links("a.exportedmap", "guard.modelinfo", "boss.modelinfo"),
        "second": sector_links("b.exportedmap", "boss.modelinfo", "guard.modelinfo"),
    }
    sectors = [Sector("second", EMPTY, ()), Sector("entry", EMPTY, ())]
    names = {"a.exportedmap", "b.exportedmap", "guard.modelinfo", "boss.modelinfo"}
    return dict(start="entry", sectors=maps), sectors, names


class ScheduleTests(unittest.TestCase):
    def test_role_order_and_counts(self):
        graph, sectors, names = example()
        plan = route(graph, sectors, capacities(dict.fromkeys(names, 1)))
        self.assertEqual(plan.entry, {"a.exportedmap", "guard.modelinfo"})
        self.assertEqual(plan.later, {"b.exportedmap", "boss.modelinfo"})
        self.assertEqual(plan.counts["missing_initial"], 2)
        self.assertEqual(plan.counts["not_preloaded_initial"], 4)

    def test_missing_map_and_nonpositive_actor_count(self):
        graph, sectors, names = example()
        without = names - {"a.exportedmap"}
        with self.assertRaises(ValueError):
            route(graph, sectors, capacities(dict.fromkeys(without, 1)))
        graph["sectors"]["second"]["initial"][token("boss.modelinfo")] = 0
        with self.assertRaises(ValueError):
            route(graph, sectors, capacities(dict.fromkeys(names, 1)))

    def test_subject_model_not_assumed_from_number(self):
        body = bytearray()
        parts = ("/main.modelinfo", "/basic.modelinfo")
        write_element(body, (parts, (), ("/anim.anim",), (), ()))
        fields = ("unit", "name", parts[0], parts[1], parts[1])
        profile = examine(3, padded(body), {3: fields}, {"unit": fields})
        graph, sectors, names = example()
        plan = route(graph, sectors, capacities(dict.fromkeys(names, 1)))
        merge_profile(plan, profile)
        self.assertTrue({"main.modelinfo", "basic.modelinfo"} <= plan.entry)
        self.assertIn("anim.anim", plan.later)
        with self.assertRaises(ValueError):
            examine(3, padded(body), {3: fields}, {"unit": fields[::-1]})

    def test_selected_cache_excludes_unrelated_files(self):
        graph, sectors, names = example()
        plan = route(graph, sectors, capacities(dict.fromkeys(names, 1)))
        with TemporaryDirectory() as space:
            root = Path(space)
            source = root / "source"
            source.mkdir()
            output_folder(root / "cache", [source])
            for wrong in (source, source / "new"):
                with self.assertRaises(ValueError):
                    output_folder(wrong, [source])
            for name in names | {"global.anim", "unused.anim", "unrelated.xml"}:
                (source / name).write_bytes(name.encode())
            files, links = subset({"mini": plan}, {"absent.anim", "global.anim"}, source)
            self.assertEqual(set(files), names | {"global.anim"})
            self.assertEqual(links["b.exportedmap"], names - {"b.exportedmap"})
            (source / "a.exportedmap").rename(source / "different.exportedmap")
            with self.assertRaises(ValueError):
                subset({"mini": plan}, set(), source)

    def test_pack_queue_and_changed_source(self):
        graph, sectors, names = example()
        plan = route(graph, sectors, capacities(dict.fromkeys(names, 1)))
        with TemporaryDirectory() as space:
            root = Path(space)
            source = root / "source"
            source.mkdir()
            pack = root / "cache"
            paths = {key: source / key for key in names | {"wave.anim"}}
            for key, path in paths.items():
                path.write_bytes(key.encode() * 192)
            stage_pack(paths, {}, pack, "lz4")
            sources = cached_files(pack, source)
            with ResourceCache(pack) as cache:
                result = run_order(cache, sources, {"mini": plan})["mini"]
                self.assertEqual(result["entry"]["read"], 2)
                self.assertEqual(result["later"]["read"], 2)
                group = {"wave.anim", "absent.anim", "guard.modelinfo", "boss.modelinfo"}
                audit = {}
                repeated = run_order(cache, sources, {"mini": plan}, (group, audit))["mini"]
                self.assertEqual(repeated["entry"]["ordered_sha256"], result["entry"]["ordered_sha256"])
                self.assertEqual(audit["distinct_in_stages"], 2)
                self.assertEqual(audit["read"], 1)
                self.assertEqual(audit["unresolved_in_cache"], 1)
                self.assertEqual(audit["distinct_after_batch"], 3)
                paths["wave.anim"].write_bytes(b"changed")
                with self.assertRaises(ValueError):
                    run_order(cache, sources, {"mini": plan}, (group, {}))
                paths["guard.modelinfo"].write_bytes(b"changed")
                with self.assertRaises(ValueError):
                    run_order(cache, sources, {"mini": plan})


if __name__ == "__main__":
    unittest.main()
