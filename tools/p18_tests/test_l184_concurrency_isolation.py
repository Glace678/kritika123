# 【模块职责】验证 P18 见证脚本的临时目录隔离、排序确定性、就绪探针与并发零抖动。
# 【上游入口与下游输出】unittest 驱动 4 个锁内见证脚本及 shore_witness 隔离包装，输出零残留证明。
# 【线程模型与不变量】20 轮并发互不共享可变路径，只读源夹具哈希前后 100% 一致且无句柄泄露。
# 【安全修改指南】严禁修改 shore_witness.py 源码；新增用例须在 -W error::ResourceWarning 下通过。
"""L184 P18 见证脚本原子临时目录、就绪探针、并发隔离与 shore_witness 隔离包装测试。"""

import gc
import hashlib
import importlib.util
import json
import os
import shutil
import socket
import sqlite3
import subprocess
import sys
import tempfile
import time
import types
import unittest
import xml.etree.ElementTree as ET
import zlib
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Thread
from unittest import mock

ROOT = Path(__file__).resolve().parents[2]
P18_DIR = Path(__file__).resolve().parent
SHORE_SCRIPT = P18_DIR / "shore_witness.py"
PORT_RETRY_TOKENS = (
    "address already in use",
    "eaddrinuse",
    "connection refused",
    "connectionrefusederror",
    "timeouterror",
    "timed out",
)
TEMP_PREFIXES = (
    "p18-atlas-",
    "p18-economy-",
    "p18-stage-",
    "p18-camera-",
    "p18-shore-isolated-",
)


class _XmlNode:
    def __init__(self, elem):
        self._elem = elem

    def find(self, path):
        found = self._elem.find(path)
        return _XmlNode(found) if found is not None else None

    def findall(self, path):
        return [_XmlNode(e) for e in self._elem.findall(path)]

    def get(self, key, default=None):
        return self._elem.get(key, default)

    @property
    def attrib(self):
        return self._elem.attrib

    def xpath(self, expr):
        attr_mode = expr.endswith("/@value")
        rel = (expr[:-7] if attr_mode else expr).lstrip("/")
        if rel.startswith(self._elem.tag + "/"):
            rel = rel[len(self._elem.tag) + 1 :]
        matches = self._elem.findall(rel)
        if attr_mode:
            return [e.attrib["value"] for e in matches if "value" in e.attrib]
        return [_XmlNode(e) for e in matches]


def _install_optional_shims():
    """仅在缺少可选三方依赖时注入轻量 stdlib 兼容层，完整依赖环境保持原样。"""
    if importlib.util.find_spec("lxml") is None and "lxml" not in sys.modules:
        lxml_mod = types.ModuleType("lxml")
        etree_mod = types.ModuleType("lxml.etree")
        etree_mod.XMLParser = lambda **kwargs: None
        etree_mod.parse = lambda path, parser=None: _XmlNode(ET.parse(path).getroot())
        etree_mod.fromstring = lambda raw, parser=None: _XmlNode(ET.fromstring(raw))
        lxml_mod.etree = etree_mod
        sys.modules.update({"lxml": lxml_mod, "lxml.etree": etree_mod})
    if importlib.util.find_spec("numpy") is None and "numpy" not in sys.modules:
        np_mod = types.ModuleType("numpy")
        np_mod.ndarray = list
        for name, val in (
            ("float32", float), ("float64", float), ("int32", int),
            ("int64", int), ("uint32", int),
            ("array", lambda obj, *a, **kw: obj),
            ("asarray", lambda obj, *a, **kw: obj),
            ("array_equal", lambda a, b: a == b),
            ("any", lambda obj, axis=None: bool(obj)),
            ("abs", lambda obj: obj),
            ("count_nonzero", lambda obj: 1),
            ("__getattr__", lambda _name: (lambda *a, **kw: None)),
        ):
            setattr(np_mod, name, val)
        sys.modules["numpy"] = np_mod
    if importlib.util.find_spec("zstandard") is None and "zstandard" not in sys.modules:
        zs_mod = types.ModuleType("zstandard")

        class _Dict:
            def __init__(self, data=b""):
                self._data = data

            def as_bytes(self):
                return self._data

        class _Codec:
            def __init__(self, *args, **kwargs):
                pass

            def compress(self, raw):
                return zlib.compress(raw)

            def decompress(self, blob):
                return zlib.decompress(blob)

        zs_mod.ZstdCompressionDict = _Dict
        zs_mod.ZstdCompressor = _Codec
        zs_mod.ZstdDecompressor = _Codec
        zs_mod.train_dictionary = lambda size, samples: _Dict(b"shim-dict")
        sys.modules["zstandard"] = zs_mod
    if importlib.util.find_spec("scipy") is None and "scipy" not in sys.modules:
        mods = {
            name: types.ModuleType(name)
            for name in (
                "scipy", "scipy.sparse", "scipy.sparse.linalg",
                "scipy.spatial", "scipy.spatial.transform",
            )
        }
        for pkg in ("scipy", "scipy.sparse", "scipy.spatial"):
            mods[pkg].__path__ = []
        mods["scipy.spatial"].cKDTree = object
        mods["scipy.spatial.transform"].Rotation = object
        mods["scipy.spatial"].transform = mods["scipy.spatial.transform"]
        mods["scipy.sparse"].linalg = mods["scipy.sparse.linalg"]
        mods["scipy"].sparse = mods["scipy.sparse"]
        mods["scipy"].spatial = mods["scipy.spatial"]
        sys.modules.update(mods)


_install_optional_shims()
for _p in (str(ROOT), str(P18_DIR)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import atlas_witness
import camera_gallery_witness
import economy_witness
import stage_stream_witness


def snapshot_tree_hashes(root):
    root = Path(root)
    return {
        path.relative_to(root).as_posix(): hashlib.sha256(path.read_bytes()).hexdigest()
        for path in sorted(root.rglob("*"), key=lambda p: p.relative_to(root).as_posix())
        if path.is_file()
    }


def list_p18_tempdirs():
    base = Path(tempfile.gettempdir())
    return {entry.name for entry in base.iterdir() if entry.name.startswith(TEMP_PREFIXES)}


def _atomic_copy_file(src, dst):
    dst = Path(dst)
    dst.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=f".{dst.name}.", dir=dst.parent)
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "wb") as out_fh, Path(src).open("rb") as in_fh:
            shutil.copyfileobj(in_fh, out_fh)
        os.replace(tmp_path, dst)
    except BaseException:
        tmp_path.unlink(missing_ok=True)
        raise


def run_shore_witness_isolated(
    source_dir, java_path, chromium_path, *,
    max_attempts=3, backoff_seconds=0.05, proof_out=None, runner=None,
):
    """不修改 shore_witness.py，为其提供独立临时工作目录与端口冲突重试门控。"""
    source_dir = Path(source_dir)
    last_error = RuntimeError("shore_witness did not run")
    for attempt in range(1, max_attempts + 1):
        with tempfile.TemporaryDirectory(prefix="p18-shore-isolated-") as tmpdir:
            work_dir = Path(tmpdir) / "work"
            shutil.copytree(source_dir, work_dir)
            cmd = [
                sys.executable, str(SHORE_SCRIPT),
                "--directory", str(work_dir),
                "--java", str(java_path), "--chromium", str(chromium_path),
            ]
            proc = (
                runner(cmd, work_dir, attempt)
                if runner is not None
                else subprocess.run(cmd, capture_output=True, text=True, check=False, timeout=20)
            )
            proof_path = work_dir / "proof.json"
            payload = json.loads(proof_path.read_text(encoding="utf-8")) if proof_path.exists() else None
            browser_fail = ""
            if isinstance(payload, dict) and isinstance(payload.get("browser"), dict):
                browser_fail = str(payload["browser"].get("failure", ""))
            err_text = f"{proc.stderr}\n{proc.stdout}\n{browser_fail}".strip()
            if proc.returncode == 0 and not browser_fail and payload is not None:
                if proof_out is not None:
                    _atomic_copy_file(proof_path, proof_out)
                return payload
            last_error = RuntimeError(err_text[-500:] or f"shore_witness rc={proc.returncode}")
            retryable = any(tok in err_text.lower() for tok in PORT_RETRY_TOKENS)
            if attempt < max_attempts and retryable:
                time.sleep(backoff_seconds * attempt)
                continue
            raise last_error
    raise last_error


def _make_fake_playwright_module():
    loc = types.SimpleNamespace(
        select_option=lambda _v: None, fill=lambda _v: None,
        check=lambda: None, screenshot=lambda: b"PNG",
    )
    page = types.SimpleNamespace(
        on=lambda *_a: None, goto=lambda _u: None, locator=lambda _s: loc,
        screenshot=lambda path: Path(path).write_bytes(b"fake-png"),
    )
    browser = types.SimpleNamespace(version="test-1.0", new_page=lambda **_kw: page, close=lambda: None)

    class _PW:
        def __enter__(self):
            return types.SimpleNamespace(chromium=types.SimpleNamespace(launch=lambda **_kw: browser))

        def __exit__(self, *exc):
            return False

    mod = types.ModuleType("playwright.sync_api")
    mod.sync_playwright = _PW
    mod.expect = lambda _loc: types.SimpleNamespace(to_have_attribute=lambda *_a: None)
    return mod


def _seed_economy_db(db_path):
    with closing(sqlite3.connect(db_path)) as conn:
        conn.execute("CREATE TABLE native(level INT, grade TEXT, step INT, common INT, equip INT, enhance INT)")
        conn.execute(
            "CREATE TABLE daily(scenario TEXT, day INT, opening INT, quest INT, drops INT, "
            "vendor INT, fees INT, trades INT, turnover INT, closing INT, carry INT)"
        )
        conn.execute("CREATE TABLE quest_gold(gold INT)")
        conn.executemany(
            "INSERT INTO native VALUES(?,?,?,?,?,?)",
            [(lv, f"G{g}", s, 1, 2, 3) for lv in range(1, 51) for g in range(9) for s in range(10)],
        )
        for scenario in ("reference", "drop_stress"):
            rows, opening = [], 100
            for day in range(365):
                quest = 240 if day == 0 else 0
                closing_bal = opening + quest
                rows.append((scenario, day, opening, quest, 0, 0, 0, 1, 10, closing_bal, 0))
                opening = closing_bal
            conn.executemany("INSERT INTO daily VALUES(?,?,?,?,?,?,?,?,?,?,?)", rows)
        conn.execute("INSERT INTO quest_gold VALUES(10)")
        conn.commit()


def _create_stage_fixture(d):
    for sub in ("fork", "source"):
        marker = d / sub / "Database/Stage/P18Private/Marker.xml"
        marker.parent.mkdir(parents=True, exist_ok=True)
        marker.write_bytes(b"<Marker>fixture-A</Marker>")
    (d / "mip_bake").write_bytes(b"fake-encoder")


def _make_stage_fakes():
    state = {"seq": 0}

    def _fake_build(fork, cache, incremental):
        cache = Path(cache)
        marker = Path(fork) / "Database/Stage/P18Private/Marker.xml"
        if incremental and (cache / "current.json").exists():
            cur = json.loads((cache / "current.json").read_text(encoding="utf-8"))
            gdir = cache / cur["id"]
            if (gdir / "pages.bin").read_bytes() != b"PAGE" or (gdir / "doors.tsv").read_bytes() != b"DOOR":
                raise ValueError("damaged cache")
            if marker.read_bytes() == (gdir / "marker.snap").read_bytes():
                return {"generation": cur["id"], "rebuilt": 0, "raw_bytes": 10, "page_bytes": 10, "payload_bytes": 10}
        state["seq"] += 1
        gid = f"gen-{state['seq']}"
        gdir = cache / gid
        gdir.mkdir(parents=True, exist_ok=True)
        for name, data in (("pages.bin", b"PAGE"), ("doors.tsv", b"DOOR"), ("keys.chd", b"CHD")):
            (gdir / name).write_bytes(data)
        (gdir / "marker.snap").write_bytes(marker.read_bytes())
        (cache / "current.json").write_text(json.dumps({"id": gid}), encoding="utf-8")
        return {"generation": gid, "rebuilt": 1, "raw_bytes": 10, "page_bytes": 10, "payload_bytes": 10}

    class _FakeStore:
        def __init__(self, cache):
            cur = json.loads((Path(cache) / "current.json").read_text(encoding="utf-8"))
            self.folder = Path(cache) / cur["id"]
            self.meta = {"files": {"a": {}}}

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

    return _fake_build, _FakeStore


class L184ConcurrencyIsolationTests(unittest.TestCase):
    def tearDown(self):
        gc.collect()

    def test_atlas_orig_rows_deterministic_order(self):
        with tempfile.TemporaryDirectory(prefix="l184-test-atlas-") as tmpdir:
            root = Path(tmpdir)
            xml_body = (
                "<allm><Stage><item><Sectors><item>"
                "<SectorLimitPoints><item value='(1,2)'/></SectorLimitPoints>"
                "</item></Sectors></item></Stage></allm>"
            )
            created = []
            for rel in ("Z_Dir/b.xml", "a_dir/A.xml", "m.xml", "A_Dir/c.xml"):
                target = root / "Database" / "Stage" / rel
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_text(xml_body, encoding="utf-8")
                created.append(target)
            expected = [
                (p.relative_to(root).as_posix().casefold(), 0, 0)
                for p in sorted(created, key=lambda p: p.relative_to(root).as_posix().casefold())
            ]
            for perm in (created, list(reversed(created)), created[2:] + created[:2]):
                with mock.patch.object(Path, "rglob", return_value=iter(perm)):
                    self.assertEqual(list(atlas_witness.orig_rows(root).keys()), expected)

    def test_atlas_summary_snapshot_20_rounds_no_residue(self):
        before_tmp = list_p18_tempdirs()
        with tempfile.TemporaryDirectory(prefix="l184-test-snap-") as tmpdir:
            caller_path = Path(tmpdir) / "shared.sqlite"
            for _ in range(20):
                self.assertEqual(atlas_witness.summary_snapshot(caller_path)["summary_queries"], 1)
            with ThreadPoolExecutor(max_workers=8) as pool:
                results = list(pool.map(lambda _: atlas_witness.summary_snapshot(caller_path), range(20)))
            self.assertEqual(len(results), 20)
            self.assertEqual(list(Path(tmpdir).iterdir()), [])
        self.assertEqual(list_p18_tempdirs() - before_tmp, set())

    def test_atlas_http_readiness_probe_and_timeout(self):
        ready = {"ok": False}

        class _Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_GET(self):
                self.send_response(200 if ready["ok"] else 503)
                self.end_headers()
                self.wfile.write(b"ok")

        server = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
        url = f"http://127.0.0.1:{server.server_address[1]}/zenith/stage-atlas/"
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            with self.assertRaises(TimeoutError):
                atlas_witness.wait_http_ready(url, timeout=0.12, interval=0.02)
            Thread(target=lambda: (time.sleep(0.05), ready.__setitem__("ok", True)), daemon=True).start()
            atlas_witness.wait_http_ready(url, timeout=1.5, interval=0.02)
        finally:
            server.shutdown()
            server.server_close()
            thread.join(1)
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            closed_port = sock.getsockname()[1]
        with self.assertRaises(TimeoutError):
            atlas_witness.wait_http_ready(f"http://127.0.0.1:{closed_port}/zenith/stage-atlas/", timeout=0.1, interval=0.02)

    def test_economy_mirrored_rerun_and_sql_no_fd_leak(self):
        before_tmp = list_p18_tempdirs()
        with tempfile.TemporaryDirectory(prefix="l184-test-econ-") as tmpdir:
            d = Path(tmpdir)
            (d / "stock").mkdir()
            (d / "stock" / "RequiredValueTable.lua").write_text("", encoding="utf-8")
            quests = d / "quests.xml"
            quests.write_text("<allm><Quests><item><CompleteReward><Gold value='10'/></CompleteReward></item></Quests></allm>", encoding="utf-8")
            (d / "solo.tsv").write_text(
                "".join(f"{lv}\tG{g}\t{s}\t1\t2\t3\n" for lv in range(1, 51) for g in range(9) for s in range(10)),
                encoding="utf-8",
            )
            before_hashes = snapshot_tree_hashes(d)
            args = types.SimpleNamespace(
                directory=d, server=d, java=Path("java"), lua=Path("lua"),
                formula_root=d, quests=quests, chromium=Path("chrome"), keep_artifacts=False,
            )
            self._verify_economy_mirrored(args)
            self._verify_economy_sql_proof(args)
            self.assertEqual(snapshot_tree_hashes(d), before_hashes)
        self.assertEqual(list_p18_tempdirs() - before_tmp, set())

    def _verify_economy_mirrored(self, args):
        fake_row = [1.0] * 20 + [1]
        write_rows = lambda src, out: Path(out).write_text("1 1 1 1 1 1 1 1\n" * len(Path(src).read_text(encoding="utf-8").splitlines()), encoding="utf-8")
        with (
            mock.patch.object(economy_witness.impact, "table_values", return_value={}),
            mock.patch.object(economy_witness.impact, "sample", return_value=fake_row),
            mock.patch.object(economy_witness.impact, "reference", return_value=[1.0] * 8),
            mock.patch.object(economy_witness.impact, "compare"),
            mock.patch.object(economy_witness.impact, "cross_check"),
            mock.patch.object(economy_witness, "java_cmd", side_effect=lambda _a, _c, _r, src, out: write_rows(src, out)),
            mock.patch.object(economy_witness, "cmd", side_effect=lambda cargs, out=None: (write_rows(cargs[3], out), "")[1]),
        ):
            self.assertEqual(economy_witness.mirrored(args)["impact_actual_sha256"], economy_witness.mirrored(args)["impact_actual_sha256"])

    def _verify_economy_sql_proof(self, args):
        def _fake_cmd(cmd_args, out=None):
            if "economy-bake" in cmd_args:
                _seed_economy_db(Path(cmd_args[cmd_args.index("--output") + 1]))
                return json.dumps({"ok": True})
            if "--html" in cmd_args:
                Path(cmd_args[cmd_args.index("--html") + 1]).write_text("<html/>", encoding="utf-8")
            return json.dumps({"cpi_low": 1.0, "cpi_high": 1.0, "outside_12pct_days": 0, "last": {"cpi": 1.0, "turnover": 10}})

        with mock.patch.object(economy_witness, "cmd", side_effect=_fake_cmd):
            self.assertEqual(economy_witness.sql_proof(args)["stock_vs_solo"]["matched_of_4500"], [4500, 4500, 4500])

    def test_stage_stream_preserves_readonly_fixtures_and_cleans_temp(self):
        before_tmp = list_p18_tempdirs()
        fake_build, fake_store = _make_stage_fakes()

        def _fake_oracle_cmd(cmd_args):
            self.assertTrue(Path(cmd_args[2]).exists())
            nums = " ".join(["10"] * 1024)
            return f"OK\ncanon 0 {nums}\npre 0 {nums}\n"

        with tempfile.TemporaryDirectory(prefix="l184-test-stage-") as tmpdir:
            d = Path(tmpdir)
            _create_stage_fixture(d)
            before_hashes = snapshot_tree_hashes(d)
            with (
                mock.patch.object(stage_stream_witness.bake, "build", side_effect=fake_build),
                mock.patch.object(stage_stream_witness, "Store", fake_store),
                mock.patch.object(stage_stream_witness, "readback_facts", return_value={"ok": True}),
                mock.patch.object(stage_stream_witness, "command", side_effect=_fake_oracle_cmd),
                tempfile.TemporaryDirectory(prefix="p18-stage-testcache-") as ctmp,
            ):
                cache_dir = Path(ctmp) / "cache"
                stage_stream_witness.proof_cache(d, cache_dir=cache_dir)
                self.assertEqual(stage_stream_witness.oracle(d, cache_dir=cache_dir)["batches"], 1024)
            self.assertEqual(snapshot_tree_hashes(d), before_hashes)
            self.assertIn(b"fixture-A", (d / "fork/Database/Stage/P18Private/Marker.xml").read_bytes())
        self.assertEqual(list_p18_tempdirs() - before_tmp, set())

    def test_camera_gallery_isolated_capture_no_residue(self):
        before_tmp = list_p18_tempdirs()
        with tempfile.TemporaryDirectory(prefix="l184-test-cam-") as tmpdir:
            out_dir = Path(tmpdir)
            (out_dir / "gallery").mkdir()
            (out_dir / "gallery" / "index.html").write_text("<html/>", encoding="utf-8")
            before_hashes = snapshot_tree_hashes(out_dir)
            args = types.SimpleNamespace(out=out_dir, chromium=Path("chrome"))
            with (
                mock.patch.dict(sys.modules, {"playwright.sync_api": _make_fake_playwright_module()}),
                mock.patch.object(camera_gallery_witness, "view", return_value=[[0]]),
                mock.patch.object(camera_gallery_witness, "diff", return_value=42),
            ):
                self.assertEqual(camera_gallery_witness.browser(args)["scene_and_pose_changed_pixels"], 42)
            self.assertEqual(snapshot_tree_hashes(out_dir), before_hashes)
            self.assertFalse((out_dir / "camera-gallery.png").exists())
        self.assertEqual(list_p18_tempdirs() - before_tmp, set())

    def test_shore_isolated_wrapper_tempdir_cleanup_and_port_retry(self):
        before_tmp = list_p18_tempdirs()
        with tempfile.TemporaryDirectory(prefix="l184-test-shore-") as tmpdir:
            src = Path(tmpdir) / "source"
            src.mkdir()
            (src / "libp18_shore_world.so").write_bytes(b"readonly-lib")
            before_hashes = snapshot_tree_hashes(src)
            seen_dirs = []

            def _flaky_runner(cmd, work_dir, attempt):
                seen_dirs.append(work_dir)
                if attempt < 3:
                    return subprocess.CompletedProcess(cmd, 1, stdout="", stderr="Address already in use")
                (work_dir / "proof.json").write_text(json.dumps({"browser": {"changed_pixels": 12}}), encoding="utf-8")
                return subprocess.CompletedProcess(cmd, 0, stdout="{}", stderr="")

            proof_dst = Path(tmpdir) / "out" / "proof.json"
            result = run_shore_witness_isolated(
                src, Path("java"), Path("chrome"), max_attempts=3, backoff_seconds=0.005,
                proof_out=proof_dst, runner=_flaky_runner,
            )
            self.assertEqual(result["browser"]["changed_pixels"], 12)
            self.assertTrue(all(not p.exists() for p in seen_dirs) and len(seen_dirs) == 3)
            self.assertTrue(proof_dst.exists())
            self.assertEqual(snapshot_tree_hashes(src), before_hashes)
        self.assertEqual(list_p18_tempdirs() - before_tmp, set())

    def test_four_locked_scripts_20_round_concurrent_zero_flake(self):
        before_tmp = list_p18_tempdirs()
        fake_build, fake_store = _make_stage_fakes()
        with tempfile.TemporaryDirectory(prefix="l184-test-20x-") as tmpdir:
            root = Path(tmpdir)
            stage_dir, cam_dir = root / "stage", root / "cam"
            _create_stage_fixture(stage_dir)
            (cam_dir / "gallery").mkdir(parents=True)
            (cam_dir / "gallery" / "index.html").write_text("<html/>", encoding="utf-8")
            before_stage, before_cam = snapshot_tree_hashes(stage_dir), snapshot_tree_hashes(cam_dir)
            cam_args = types.SimpleNamespace(out=cam_dir, chromium=Path("chrome"))

            def _one_round(idx):
                self.assertEqual(atlas_witness.summary_snapshot(root / f"s-{idx}.sqlite")["summary_queries"], 1)
                stage_stream_witness.proof_cache(stage_dir)
                self.assertEqual(camera_gallery_witness.browser(cam_args)["scene_and_pose_changed_pixels"], 7)
                return idx

            with (
                mock.patch.object(stage_stream_witness.bake, "build", side_effect=fake_build),
                mock.patch.object(stage_stream_witness, "Store", fake_store),
                mock.patch.object(stage_stream_witness, "readback_facts", return_value={"ok": True}),
                mock.patch.dict(sys.modules, {"playwright.sync_api": _make_fake_playwright_module()}),
                mock.patch.object(camera_gallery_witness, "view", return_value=[[0]]),
                mock.patch.object(camera_gallery_witness, "diff", return_value=7),
                ThreadPoolExecutor(max_workers=8) as pool,
            ):
                done = list(pool.map(_one_round, range(20)))
            self.assertEqual(sorted(done), list(range(20)))
            self.assertEqual(snapshot_tree_hashes(stage_dir), before_stage)
            self.assertEqual(snapshot_tree_hashes(cam_dir), before_cam)
        self.assertEqual(list_p18_tempdirs() - before_tmp, set())


if __name__ == "__main__":
    unittest.main()
