"""【模块职责】验证自有八格秘境通路和普通硬件建议。
【上游入口与下游输出】Windows Python 运行这些可重复的独立组件测试；输出确定性摘要。
【线程模型与不变量】合成能力信息不当作实体硬件，地图为本机原创小格。
【安全修改指南】不读原版地图、玩家、驱动设置或真实设备状态。
"""
import hashlib
import json
import unittest
from pathlib import Path, PurePosixPath
from tempfile import TemporaryDirectory
from subprocess import CompletedProcess
from unittest.mock import patch

import zenith_owned_rift as rift
import zenith_mpc_hardware_tuner as mpc


class OwnedRiftAndHardware(unittest.TestCase):
    def test_seeded_owned_walks(self):
        rows = []
        for seed in (*range(48), 2147483647, 4294967295):
            field, roles, entry, route, search = rift.generate(seed)
            self.assertEqual(len(field), 8)
            self.assertGreaterEqual(search, 1)
            self.assertLessEqual(search, rift.BUDGET)
            for cell, tile in enumerate(field):
                adjacent = [rift.adjacent(cell, d) for d in range(4)]
                expected = tuple(None if other is None else field[other].ports[rift.opposite(direction)]
                                 for direction, other in enumerate(adjacent))
                self.assertEqual(tile.ports, expected)
            self.assertEqual(rift.validate(field, roles, entry), route)
            steps = rift.walk(field, roles, entry, route)
            self.assertEqual(steps[-1][1], 3)
            self.assertEqual(len(steps), len(route) + 1)
            rows.append((seed, [(tile.shape, tile.ports, tile.weight) for tile in field],
                         roles, entry, route, search, steps))
        print("OWNED_RIFT_50 " + hashlib.sha256(json.dumps(rows, sort_keys=True).encode()).hexdigest())

    def test_walk_refuses_invalid_moves(self):
        field, roles, entry, _, _ = rift.generate(73)
        for text in ("?", "N" * 129):
            with self.assertRaises(ValueError):
                rift.walk(field, roles, entry, text)

    def test_fixed_profile_decision_boundaries(self):
        inputs = ((0, 4, "unknown", "potato", 30, 384),
                  (1023, 8, "Intel", "potato", 30, 384),
                  (1024, 4, "Intel", "legacy-1gb", 60, 768),
                  (2047, 4, "AMD", "legacy-1gb", 60, 768),
                  (2048, 8, "Intel Iris", "ultrabook", 60, 1536),
                  (4095, 6, "NVIDIA", "legacy-2gb", 60, 1792),
                  (4096, 11, "Intel", "desktop-mid", 120, 3584),
                  (8191, 11, "NVIDIA", "desktop-mid", 120, 3584),
                  (4096, 12, "NVIDIA", "desktop-high", 144, 3276),
                  (8192, 12, "NVIDIA", "desktop-high", 144, 6144),
                  (8192, 11, "NVIDIA", "desktop-gpu-balanced", 144, 6144))
        rows = []
        for vram, cores, gpu, prefix, fps, budget in inputs:
            result = mpc.select_mpc_profile({"vram_mb": vram, "cpu_cores": cores, "gpu_name": gpu})
            self.assertTrue(result["recommended_profile"].startswith(prefix))
            self.assertTrue(result["profile_exists"])
            self.assertEqual(result["target_fps"], fps)
            self.assertEqual(result["vram_budget_mb"], budget)
            rows.append(result)
        print("MPC_11 " + hashlib.sha256(json.dumps(rows, sort_keys=True).encode()).hexdigest())

    def test_ordinary_cpu_affinity_denied_reports_fallback(self):
        with (patch.object(mpc.os, "sched_getaffinity", side_effect=OSError("owned fixture"), create=True),
              patch.object(mpc.os, "cpu_count", return_value=6),
              patch.object(mpc.platform, "system", return_value="FixtureOS")):
            result = mpc.probe_hardware()
        self.assertEqual(result["cpu_cores"], 6)
        self.assertIn("affinity unavailable", result["probe_notice"])
        self.assertEqual(result["memory_source"], "not measured")

    def test_windows_utf8_child_pipe(self):
        raw = json.dumps({"name": "自造图形适配器", "vram": 2048, "memory": 8192},
                         ensure_ascii=False).encode("utf-8")

        def output(args, **kwargs):
            # The old actual localized Windows process lost stdout in its text reader.
            if kwargs.get("text"):
                return CompletedProcess(args, 0, stdout=None)
            self.assertIn("[Console]::OutputEncoding", args[-1])
            return CompletedProcess(args, 0, stdout=raw, stderr=b"")

        with patch.object(mpc.subprocess, "run", side_effect=output):
            values = {}
            mpc.windows_probe(values)
        self.assertEqual(values["gpu_name"], "自造图形适配器")
        self.assertEqual((values["vram_mb"], values["ram_mb"]), (2048, 8192))

    def local_cgroup(self, membership, limits):
        # Windows runs ordinary pure fixtures for the kernel path layout; it does not impersonate Linux hardware.
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            proc = root / "proc"
            (proc / "self").mkdir(parents=True)
            (proc / "meminfo").write_text("MemTotal: 16777216 kB\n", encoding="ascii")
            if membership is not None:
                (proc / "self" / "cgroup").write_text(membership, encoding="utf8")
            cgroups = root / "sys" / "fs" / "cgroup"
            cgroups.mkdir(parents=True)
            for scope, (memory, cpu) in limits.items():
                directory = cgroups / scope
                directory.mkdir(parents=True, exist_ok=True)
                (directory / "memory.max").write_text(memory, encoding="ascii")
                (directory / "cpu.max").write_text(cpu, encoding="ascii")

            def path(value):
                absolute = PurePosixPath(value)
                return root.joinpath(*absolute.parts[1:])

            with patch.object(mpc, "Path", side_effect=path):
                return mpc.linux_limits()

    def test_nested_cgroup_effective_quota(self):
        actual = self.local_cgroup("0::/desktop/worker\n", {
            "": ("max", "max 100000"), "desktop": ("8589934592", "250000 100000"),
            "desktop/worker": ("4294967296", "180000 100000"),
        })
        self.assertEqual(actual, (4096, 2))

    def test_parent_tighter_than_child(self):
        actual = self.local_cgroup("0::/parent/child\n", {
            "": ("max", "max 100000"), "parent": ("2147483648", "100000 100000"),
            "parent/child": ("8589934592", "max 100000"),
        })
        self.assertEqual(actual, (2048, 1))

    def test_root_only_and_no_unified_membership(self):
        expected = (8192, 3)
        data = {"": ("8589934592", "250000 100000")}
        self.assertEqual(self.local_cgroup("0::/\n", data), expected)
        self.assertEqual(self.local_cgroup(None, data), expected)

    def test_available_affinity_is_reported(self):
        with (patch.object(mpc.os, "sched_getaffinity", return_value={1, 3, 4}, create=True),
              patch.object(mpc.os, "cpu_count", return_value=8),
              patch.object(mpc.platform, "system", return_value="FixtureOS")):
            result = mpc.probe_hardware()
        self.assertEqual(result["cpu_cores"], 3)
        self.assertEqual(result["probe_notice"], "")


if __name__ == "__main__":
    unittest.main()
