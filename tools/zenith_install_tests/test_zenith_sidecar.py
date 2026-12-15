# 【模块职责】验证合成旁路安装、损坏拒绝、切换中断恢复和回滚，不访问用户内容。
# 【上游入口与下游输出】用显式空白临时根和 pwsh 启动夹具；标准输出给出原始耗时和检查结果。
# 【线程模型与不变量】单进程逐项检查；只中止自己启动且已到受控断点的合成 PowerShell 进程。
# 【安全修改指南（供人类与轻量 AI 阅读）】不把合成文件、模拟占用或失败门槛当作真实验收。
import base64
import hashlib
import json
import os
import secrets
import selectors
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def inventory(root):
    return {
        str(path.relative_to(root)): sha(path)
        for path in root.rglob("*") if path.is_file()
    }


class Fixture:
    def __init__(self, base):
        self.script = base / "zenith-sidecar.ps1"
        shutil.copyfile(Path(__file__).with_name(self.script.name), self.script)
        self.token = secrets.token_hex(16)
        self.data = base / "synthetic-test"
        self.root = self.data / "deploy"
        self.root.mkdir(parents=True)
        (self.root / "zenith-synthetic-root").write_text(self.token, encoding="ascii")
        self.lock = self.root / "sidecar.lock"
        self.lock.touch(exist_ok=False)
        self.pointer = self.root / "active.ref"
        self.stock = self.data / "stock-not-passed-to-installer"
        self.stock.mkdir()
        for i in range(22):
            (self.stock / f"virtual-{i:02}.txt").write_text(f"fixture {i}", encoding="ascii")
        (self.stock / "synthetic-db.marker").touch(exist_ok=False)
        (self.stock / "synthetic-resource.marker").touch(exist_ok=False)
        self.before = inventory(self.stock)
        self.results = {}

    def package(self, name, text):
        folder = self.data / name
        (folder / "tools").mkdir(parents=True)
        payload = folder / "tools/a.txt"
        payload.write_text(text, encoding="ascii")
        manifest = folder / "manifest.tsv"
        manifest.write_text(f"{sha(payload)} {payload.stat().st_size} tools/a.txt\n", encoding="ascii")
        return folder, sha(manifest)

    def argv(self, action, payload=None):
        args = ["pwsh", "-NoProfile", "-NonInteractive", "-File", str(self.script)]
        args += ["-Action", action, "-Root", str(self.root), "-FixtureToken", self.token]
        if payload:
            folder, digest = payload
            args += ["-Package", str(folder), "-ApprovedSha256", digest]
        return args

    def run(self, name, action, payload=None, valid=True, synthetic=True, reason=""):
        args = self.argv(action, payload)
        if synthetic:
            args.append("-SyntheticOnly")
        start = time.perf_counter_ns()
        result = subprocess.run(args, capture_output=True, text=True, timeout=15)
        elapsed = time.perf_counter_ns() - start
        assert (result.returncode == 0) == valid, (name, result.stdout, result.stderr)
        diagnostic = result.stderr if result.stderr else result.stdout
        diagnostic = " ".join(diagnostic.split())
        assert not reason or reason in diagnostic, (name, diagnostic)
        assert inventory(self.stock) == self.before
        self.results[name] = {"exit": result.returncode, "elapsedNs": elapsed, "reason": reason}

    @staticmethod
    def ready(child, sentinel):
        with selectors.DefaultSelector() as ready:
            ready.register(child.stdout, selectors.EVENT_READ)
            assert ready.select(12), "fixture rendezvous timed out"
        assert child.stdout.readline().strip() == sentinel

    def cut(self, action, payload=None):
        argv = self.argv(action, payload)
        argv += ["-SyntheticOnly", "-FixturePause", action.lower()]
        snapshot = self.pointer.read_bytes()
        start = time.perf_counter_ns()
        with subprocess.Popen(argv, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True) as child:
            try:
                self.ready(child, "FIXTURE_READY_BEFORE_COMMIT")
            finally:
                if child.poll() is None:
                    child.kill()
                assert child.wait(timeout=8) != 0
        assert self.pointer.read_bytes() == snapshot and inventory(self.stock) == self.before
        elapsed = time.perf_counter_ns() - start
        self.results[f"interrupted-{action.lower()}"] = {"exit": child.returncode, "elapsedNs": elapsed}

    def lease(self):
        args = ["pwsh", "-NoProfile", "-NonInteractive", "-Command", "-"]
        with subprocess.Popen(args, stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True) as child:
            try:
                prefix = "$p = [Text.Encoding]::UTF8.GetString([Convert]::FromBase64String('%s')); "
                encoded = base64.b64encode(os.fsencode(self.lock)).decode("ascii")
                code = prefix % encoded + "$l = [IO.File]::Open($p,'Open','ReadWrite','None'); "
                child.stdin.write(code + "Write-Output READY; Start-Sleep -Seconds 20\n")
                child.stdin.flush()
                self.ready(child, "READY")
                previous = self.pointer.read_bytes()
                self.run("exclusive-lease-held", "Rollback", valid=False, reason="being used")
                assert self.pointer.read_bytes() == previous
            finally:
                if child.poll() is None:
                    child.kill()
                child.wait(timeout=8)


def faults(fix, new):
    bad = fix.package("damaged", "unaltered expected")
    (bad[0] / "tools/a.txt").write_text("changed", encoding="ascii")
    fix.run("damaged", "Install", bad, valid=False, reason="Incomplete or damaged member.")
    missing = fix.package("missing", "missing")
    (missing[0] / "tools/a.txt").unlink()
    fix.run("missing", "Install", missing, valid=False)
    extra = fix.package("extra", "extra")
    (extra[0] / "tools/unlisted.txt").touch(exist_ok=False)
    fix.run("unlisted", "Install", extra, valid=False, reason="Unlisted file")
    case = fix.package("case", "case")
    (case[0] / "tools/A.txt").write_bytes((case[0] / "tools/a.txt").read_bytes())
    manifest = case[0] / "manifest.tsv"
    line = manifest.read_text(encoding="ascii")
    manifest.write_text(line + line.replace("tools/a.txt", "tools/A.txt"), encoding="ascii")
    fix.run("case-conflict", "Install", (case[0], sha(manifest)), valid=False)
    travel = fix.package("traversal", "unsafe")
    manifest = travel[0] / "manifest.tsv"
    line = manifest.read_text(encoding="ascii")
    manifest.write_text(line.replace("tools/a.txt", "tools/../outside.txt"), encoding="ascii")
    fix.run("traversal", "Install", (travel[0], sha(manifest)), valid=False, reason="Unsafe path component.")
    link = fix.package("link", "link")
    member = link[0] / "tools/a.txt"
    member.unlink()
    member.symlink_to(new[0] / "tools/a.txt")
    fix.run("symlink", "Install", link, valid=False, reason="Links and reparse nodes")
    fix.run("unapproved", "Install", (new[0], "f" * 64), valid=False, reason="Unapproved or damaged")


def scenario(fix):
    old = fix.package("version-old", "old content")
    new = fix.package("version-new", "new content")
    fix.run("real-activation-blocked", "Install", old, valid=False, synthetic=False, reason="No real activation")
    fix.run("old-install", "Install", old)
    startup, baseline = fix.pointer.read_bytes(), inventory(fix.root)
    old_tree = fix.root / ("release-" + old[1])
    new_tree = fix.root / ("release-" + new[1])
    original_release = inventory(old_tree)
    faults(fix, new)
    assert inventory(fix.root) == baseline
    fix.cut("Install", new)
    assert new_tree.is_dir() and fix.pointer.read_bytes() == startup
    orphan_member = new_tree / "tools/a.txt"
    original_orphan = orphan_member.read_bytes()
    orphan_member.write_text("damaged orphan", encoding="ascii")
    fix.run("corrupt-orphan", "Install", new, valid=False, reason="Incomplete or damaged member.")
    assert orphan_member.read_text(encoding="ascii") == "damaged orphan"
    assert fix.pointer.read_bytes() == startup
    orphan_member.write_bytes(original_orphan)
    fix.run("resume-install", "Install", new)
    assert fix.pointer.read_text(encoding="ascii") == new[1] + "|" + old[1]
    recovery_snapshot = fix.pointer.read_bytes()
    old_payload = old_tree / "tools/a.txt"
    original_bytes = old_payload.read_bytes()
    old_payload.write_text("corrupt", encoding="ascii")
    fix.run("corrupt-previous", "Rollback", valid=False, reason="Incomplete or damaged member.")
    assert fix.pointer.read_bytes() == recovery_snapshot
    old_payload.write_bytes(original_bytes)
    fix.lease()
    fix.cut("Rollback")
    fix.run("resume-rollback", "Rollback")
    assert fix.pointer.read_bytes() == startup and inventory(old_tree) == original_release
    assert inventory(fix.stock) == fix.before
    assert new_tree.is_dir() and sha(new_tree / "manifest.tsv") == new[1]
    fix.run("rollback-to-empty-selection", "Rollback")
    assert fix.pointer.read_text(encoding="ascii") == "-|-"
    return {
        "scope": "Linux PowerShell 7 synthetic local directory only",
        "retainedImmutableVersion": True,
        "stockBefore": fix.before,
        "stockAfter": inventory(fix.stock),
        "checks": fix.results,
    }


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Run with Python checks enabled.")
    if len(sys.argv) != 2:
        raise SystemExit("Supply one existing dedicated local scratch directory.")
    scratch = Path(sys.argv[1]).resolve(strict=True)
    if not scratch.is_dir() or any(scratch.iterdir()):
        raise SystemExit("Scratch directory must be empty.")
    with tempfile.TemporaryDirectory(prefix="owned-fixture-", dir=scratch) as scratch_run:
        print(json.dumps(scenario(Fixture(Path(scratch_run))), indent=2))
