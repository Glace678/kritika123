# 【模块职责】验证 chd_benchmark 的 P50/P95/P99 分位统计、35 ns 与 P99 退出码门禁及零拷贝块基准。
# 【上游入口与下游输出】通过确定性模拟样本和临时编译的 chd_oracle 核验统计精度与 chd_witness 兼容性。
# 【线程模型与不变量】每个用例使用独立临时目录，不写入仓库源码目录；计时路径不残留 tracemalloc 状态。
# 【安全修改指南（供人类与轻量 AI 阅读）】变更分位算法或退出码门槛时同步检查 34 ns、36 ns 与 --max-p99-ns 用例。
import io
import json
import mmap
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
import tracemalloc
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from kritika_client_toolkit.fast_streaming import chd_benchmark
from kritika_client_toolkit.fast_streaming.chd_catalog import catalog
from kritika_client_toolkit.fast_streaming.chd_witness import native_scope, validate


def _build_index_fixture(root, count=128):
    inventory = root / "inventory.jsonl"
    folder = root / "index"
    with inventory.open("w", encoding="utf-8") as stream:
        for idx in range(count):
            row = dict(pair="scene", path=f"scene/mesh_{idx}", offset=idx * 64, zsize=16, size=64)
            stream.write(json.dumps(row) + "\n")
    catalog(inventory, folder)
    return inventory, folder


def _fake_oracle_output(slots, seed, canonical_raw, prehashed_raw, batch=1024, digest="987654321"):
    blocks = len(canonical_raw)
    header = f"slots {slots} conflicts 0 readable 0 batch {batch} blocks {blocks} seed {seed}"
    line_a = "canonical_utf8 " + digest + " " + " ".join(str(v) for v in canonical_raw)
    line_b = "prehashed " + digest + " " + " ".join(str(v) for v in prehashed_raw)
    return "\n".join((header, line_a, line_b)) + "\n"


def _make_fake_popen(slots, run_specs, batch=1024):
    iterator = iter(run_specs)

    def _popen(*_args, **_kwargs):
        pid, canonical_raw, prehashed_raw = next(iterator)
        seed = int(_args[0][-1])
        stdout = _fake_oracle_output(slots, seed, canonical_raw, prehashed_raw, batch=batch)
        proc = mock.Mock()
        proc.pid = pid
        proc.returncode = 0
        proc.communicate.return_value = (stdout, "")
        return proc

    return _popen


class BenchmarkPercentileAndGateTests(unittest.TestCase):
    def test_percentile_bounds_and_accuracy(self):
        ordered = list(range(1, 101))
        self.assertEqual(chd_benchmark._percentile(ordered, 0.95), 96)
        self.assertEqual(chd_benchmark._percentile(ordered, 0.99), 100)
        for length in (1, 2, 3, 20, 1024):
            values = list(range(10, 10 + length))
            p95 = chd_benchmark._percentile(values, 0.95)
            p99 = chd_benchmark._percentile(values, 0.99)
            self.assertLessEqual(p95, p99)
            self.assertIn(p95, values)
            self.assertIn(p99, values)
        with self.assertRaises(ValueError):
            chd_benchmark._percentile([], 0.95)

    def test_sample_and_experiment_percentiles_and_witness_compat(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            _, folder = _build_index_fixture(root, count=64)
            fake_oracle = root / "fake_oracle"
            fake_oracle.write_bytes(b"oracle-stub")

            batch = 1000
            blocks = 1000
            # Build unsorted distributions with known p50, p95, p99 (in ns/lookup).
            run_specs = []
            for idx, (pid, base, tail95, tail99) in enumerate(
                ((1001, 30, 60, 100), (1002, 32, 64, 108), (1003, 34, 68, 120))
            ):
                canonical = [base * batch] * 940 + [tail95 * batch] * 45 + [tail99 * batch] * 15
                canonical.reverse()
                prehashed = [10 * batch] * 940 + [15 * batch] * 45 + [25 * batch] * 15
                run_specs.append((pid, canonical, prehashed))

            fake_popen = _make_fake_popen(64, run_specs, batch)
            with mock.patch.object(chd_benchmark.subprocess, "Popen", side_effect=fake_popen):
                receipt = chd_benchmark.experiment(fake_oracle, folder)

            self.assertFalse(tracemalloc.is_tracing())
            self.assertEqual(receipt["medians_ns"]["canonical_utf8"], [30.0, 32.0, 34.0])
            self.assertEqual(receipt["p95_ns"]["canonical_utf8"], [60.0, 64.0, 68.0])
            self.assertEqual(receipt["p99_ns"]["canonical_utf8"], [100.0, 108.0, 120.0])
            self.assertEqual(receipt["p95_ns"]["prehashed"], [15.0, 15.0, 15.0])
            self.assertEqual(receipt["p99_ns"]["prehashed"], [25.0, 25.0, 25.0])
            self.assertTrue(receipt["paths_below_40ns"])
            self.assertTrue(receipt["paths_below_35ns"])
            # Ensure original raw_ns order was preserved (reversed list starts with tail99).
            self.assertEqual(receipt["runs"][0]["canonical_utf8"]["raw_ns"][0], 100 * batch)
            self.assertEqual(len(receipt["runs"][0]["canonical_utf8"]["raw_ns"]), blocks)
            # Ensure full compatibility with chd_witness.native_scope.
            native_scope(receipt, dict(image_size=64, conflicts=0))

    def test_cli_exit_code_35ns_gate_and_max_p99_gate(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            _, folder = _build_index_fixture(root, count=64)
            fake_oracle = root / "fake_oracle"
            fake_oracle.write_bytes(b"oracle-stub")
            batch = 1000

            def run_cli(p50_ns, p99_ns, report_name, extra_args=()):
                canonical = [int(p50_ns * batch)] * 985 + [int(p99_ns * batch)] * 15
                prehashed = [10 * batch] * 1000
                specs = [(2001, canonical, prehashed), (2002, canonical, prehashed), (2003, canonical, prehashed)]
                report = root / report_name
                argv = [str(fake_oracle), str(folder), str(report), *extra_args]
                with mock.patch.object(
                    chd_benchmark.subprocess, "Popen", side_effect=_make_fake_popen(64, specs, batch)
                ), mock.patch("sys.stdout", new=io.StringIO()):
                    code = chd_benchmark.main(argv)
                return code, json.loads(report.read_text(encoding="utf-8"))

            # 36 ns is below 40 ns but above 35 ns -> must return exit code 1.
            code_36, receipt_36 = run_cli(36, 80, "r36.json")
            self.assertEqual(code_36, 1)
            self.assertTrue(receipt_36["paths_below_40ns"])
            self.assertFalse(receipt_36["paths_below_35ns"])

            # 34 ns is below 35 ns -> must return exit code 0.
            code_34, receipt_34 = run_cli(34, 80, "r34.json")
            self.assertEqual(code_34, 0)
            self.assertTrue(receipt_34["paths_below_35ns"])

            # 34 ns p50 with 108 ns p99 fails --max-p99-ns 100 and passes --max-p99-ns 110.
            code_p99_fail, _ = run_cli(34, 108, "rp99_fail.json", ("--max-p99-ns", "100"))
            self.assertEqual(code_p99_fail, 1)
            code_p99_pass, _ = run_cli(34, 108, "rp99_pass.json", ("--max-p99-ns", "110"))
            self.assertEqual(code_p99_pass, 0)

    def test_mmap_block_benchmark_and_heap_allocation_helper(self):
        with TemporaryDirectory() as tmp:
            blob = Path(tmp) / "blocks.bin"
            block_size = 65536
            blob.write_bytes(bytes((i * 131) & 255 for i in range(block_size * 4)))

            stats = chd_benchmark.benchmark_mmap_blocks(blob, block_size=block_size, iterations=64)
            self.assertTrue(stats["page_aligned"])
            self.assertEqual(stats["block_size"], block_size)
            self.assertEqual(stats["aligned_blocks"], 4)
            self.assertGreaterEqual(stats["p50_us"], 0.0)
            self.assertLessEqual(stats["p50_us"], stats["p95_us"])
            self.assertLessEqual(stats["p95_us"], stats["p99_us"])

            with self.assertRaises(ValueError):
                chd_benchmark.benchmark_mmap_blocks(blob, block_size=1000, iterations=4)
            with self.assertRaises(ValueError):
                chd_benchmark.benchmark_mmap_blocks(blob, block_size=block_size * 8, iterations=4)

            with blob.open("rb") as source:
                mapping = mmap.mmap(source.fileno(), 0, access=mmap.ACCESS_READ)
                view = memoryview(mapping)
                try:
                    def zero_copy_read():
                        acc = 0
                        for idx in range(4):
                            piece = view[idx * block_size:(idx + 1) * block_size]
                            acc ^= piece[0] ^ piece[-1]
                            piece.release()
                        return acc

                    def copy_read():
                        return bytes(view[0:block_size])

                    zero_alloc = chd_benchmark.measure_heap_allocation(zero_copy_read)
                    copy_alloc = chd_benchmark.measure_heap_allocation(copy_read)
                finally:
                    view.release()
                    mapping.close()

            self.assertFalse(tracemalloc.is_tracing())
            self.assertLess(zero_alloc["peak_delta_bytes"], 8192)
            self.assertGreaterEqual(copy_alloc["peak_delta_bytes"], block_size)

    def test_real_chd_oracle_end_to_end(self):
        compiler = shutil.which("g++")
        if not compiler:
            self.skipTest("g++ not available")
        oracle_src = ROOT / "kritika_client_toolkit" / "fast_streaming" / "chd_oracle.cpp"
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            oracle_bin = root / "chd_oracle"
            subprocess.run(
                [compiler, "-std=c++20", "-O3", str(oracle_src), "-o", str(oracle_bin)],
                check=True,
                capture_output=True,
                text=True,
            )
            inventory, folder = _build_index_fixture(root, count=256)
            receipt = chd_benchmark.experiment(oracle_bin, folder)
            for label in ("canonical_utf8", "prehashed"):
                p50 = receipt["medians_ns"][label][1]
                p95 = receipt["p95_ns"][label][1]
                p99 = receipt["p99_ns"][label][1]
                self.assertGreater(p50, 0.0)
                self.assertLessEqual(p50, p95)
                self.assertLessEqual(p95, p99)

            witness = validate(inventory, folder, oracle_bin)
            self.assertIn("p95_ns", witness["native"])
            self.assertIn("p99_ns", witness["native"])
            self.assertEqual(witness["domain"]["unique_keys"], 256)

    def test_mmap_page_touch_counts_and_compat_stride(self):
        with TemporaryDirectory() as tmp:
            blob = Path(tmp) / "blocks.bin"
            block_size = 65536
            blob.write_bytes(bytes((i * 73) & 255 for i in range(block_size * 4)))

            stats = chd_benchmark.benchmark_mmap_blocks(blob, block_size=block_size, iterations=32)
            self.assertEqual(stats["page_size"], mmap.PAGESIZE)
            self.assertEqual(stats["pages_touched_per_block"], max(1, block_size // mmap.PAGESIZE))
            if mmap.PAGESIZE == 4096:
                self.assertEqual(stats["pages_touched_per_block"], 16)
            self.assertFalse(stats["prefetch_enabled"])
            self.assertFalse(stats["prefetch_applied"])

            compat = chd_benchmark.benchmark_mmap_blocks(
                blob, block_size=block_size, iterations=16, page_stride=block_size
            )
            self.assertEqual(compat["pages_touched_per_block"], 2)
            self.assertEqual(compat["page_stride"], block_size)

            with self.assertRaises(ValueError):
                chd_benchmark.benchmark_mmap_blocks(blob, block_size=block_size, iterations=4, page_stride=0)
            with self.assertRaises(ValueError):
                chd_benchmark.benchmark_mmap_blocks(
                    blob, block_size=block_size, iterations=4, prefetch_window_blocks=0
                )

    def test_mmap_small_and_unaligned_blocks_and_prefetch_alignment(self):
        page_size = mmap.PAGESIZE
        self.assertEqual(chd_benchmark._align_prefetch_range(3000, 6000, 10000, 4096), (0, 10000))
        self.assertEqual(chd_benchmark._align_prefetch_range(5000, 2000, 20000, 4096), (4096, 4096))

        with TemporaryDirectory() as tmp:
            blob = Path(tmp) / "unaligned.bin"
            blob.write_bytes(bytes((i * 29) & 255 for i in range(page_size * 3 + 123)))

            for small_size in (1, min(1024, page_size - 1)):
                stats = chd_benchmark.benchmark_mmap_blocks(
                    blob, block_size=small_size, iterations=16, prefetch=True, require_page_aligned=False
                )
                self.assertEqual(stats["pages_touched_per_block"], 1)
                self.assertFalse(stats["page_aligned"])

            non_multiple = page_size + 1904
            stats_nm = chd_benchmark.benchmark_mmap_blocks(
                blob, block_size=non_multiple, iterations=16, prefetch=True, require_page_aligned=False
            )
            self.assertEqual(stats_nm["pages_touched_per_block"], 2)
            self.assertFalse(stats_nm["page_aligned"])

    def test_mmap_prefetch_posix_and_fallback_without_madvise(self):
        with TemporaryDirectory() as tmp:
            blob = Path(tmp) / "prefetch.bin"
            block_size = 65536
            payload = bytes((i * 97) & 255 for i in range(block_size * 4))
            blob.write_bytes(payload)

            stats = chd_benchmark.benchmark_mmap_blocks(
                blob, block_size=block_size, iterations=16, prefetch=True, prefetch_window_blocks=2
            )
            self.assertTrue(stats["prefetch_enabled"])
            self.assertEqual(stats["prefetch_window_blocks"], 2)
            if hasattr(mmap, "MADV_WILLNEED"):
                self.assertTrue(stats["prefetch_applied"])

            class NoMadviseMapping(bytearray):
                def close(self):
                    pass

            with mock.patch.object(chd_benchmark.mmap, "mmap", return_value=NoMadviseMapping(payload)):
                fallback = chd_benchmark.benchmark_mmap_blocks(
                    blob, block_size=block_size, iterations=8, prefetch=True
                )
            self.assertTrue(fallback["prefetch_enabled"])
            self.assertFalse(fallback["prefetch_applied"])
            self.assertEqual(fallback["pages_touched_per_block"], max(1, block_size // mmap.PAGESIZE))

    def test_cli_mmap_prefetch_flag_propagates_to_receipt(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            _, folder = _build_index_fixture(root, count=64)
            fake_oracle = root / "fake_oracle"
            fake_oracle.write_bytes(b"oracle-stub")
            blob = root / "cli_blocks.bin"
            blob.write_bytes(bytes((i * 41) & 255 for i in range(65536 * 2)))
            report = root / "cli_prefetch_report.json"

            batch = 1000
            canonical = [30 * batch] * 1000
            prehashed = [10 * batch] * 1000
            specs = [(3001, canonical, prehashed), (3002, canonical, prehashed), (3003, canonical, prehashed)]
            argv = [
                str(fake_oracle),
                str(folder),
                str(report),
                "--mmap-block-file",
                str(blob),
                "--block-size",
                "65536",
                "--block-iterations",
                "8",
                "--mmap-prefetch",
                "--mmap-prefetch-window-blocks",
                "2",
            ]
            with mock.patch.object(
                chd_benchmark.subprocess, "Popen", side_effect=_make_fake_popen(64, specs, batch)
            ), mock.patch("sys.stdout", new=io.StringIO()):
                code = chd_benchmark.main(argv)

            self.assertEqual(code, 0)
            receipt = json.loads(report.read_text(encoding="utf-8"))
            mm_stats = receipt["mmap_blocks"]
            self.assertTrue(mm_stats["prefetch_enabled"])
            self.assertEqual(mm_stats["prefetch_window_blocks"], 2)
            self.assertEqual(mm_stats["page_size"], mmap.PAGESIZE)
            self.assertEqual(mm_stats["pages_touched_per_block"], max(1, 65536 // mmap.PAGESIZE))
            if hasattr(mmap, "MADV_WILLNEED"):
                self.assertTrue(mm_stats["prefetch_applied"])


if __name__ == "__main__":
    unittest.main()
