# 【模块职责】验证合成旁路安装、损坏拒绝、切换中断恢复、幂等流转与零残留回滚，不访问用户内容。
# 【上游入口与下游输出】支持 --engine {powershell,pwsh} 与可选空白临时根；标准输出给出耗时与零残留检查结果。
# 【线程模型与不变量】单进程逐项检查；只中止自己启动且已到受控断点的合成 PowerShell 进程。
# 【安全修改指南（供人类与轻量 AI 阅读）】不把合成文件、模拟占用或失败门槛当作真实验收。
import argparse
import base64
import hashlib
import json
import os
import platform
import queue
import secrets
import shutil
import signal
import stat
import subprocess
import tempfile
import threading
import time
from pathlib import Path


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def inventory(root):
    return {
        path.relative_to(root).as_posix(): sha(path)
        for path in sorted(root.rglob("*")) if path.is_file()
    }


def transient_entries(root):
    return sorted(
        entry.name for entry in root.iterdir()
        if entry.name.startswith(("stage-", "commit-", "old-"))
    )


def release_entries(root):
    return sorted(
        entry.name for entry in root.iterdir()
        if entry.name.startswith("release-")
    )


def kill_process(child):
    if child.poll() is not None:
        return
    if os.name != "nt":
        os.killpg(child.pid, signal.SIGKILL)
    else:
        child.kill()


class Fixture:
    def __init__(self, base, engine="pwsh"):
        self.engine = engine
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
        self.initial_deploy = inventory(self.root)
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

    def argv(self, action, payload=None, extra_args=None):
        args = [self.engine, "-NoProfile", "-NonInteractive"]
        if os.name == "nt":
            args += ["-ExecutionPolicy", "Bypass"]
        args += ["-File", str(self.script), "-Action", action, "-Root", str(self.root), "-FixtureToken", self.token]
        if payload:
            folder, digest = payload
            args += ["-Package", str(folder), "-ApprovedSha256", digest]
        if extra_args:
            args += list(extra_args)
        return args

    def run(self, name, action, payload=None, valid=True, synthetic=True, reason="", extra_args=None):
        args = self.argv(action, payload, extra_args=extra_args)
        if synthetic:
            args.append("-SyntheticOnly")
        start = time.perf_counter_ns()
        result = subprocess.run(args, capture_output=True, text=True, errors="replace", timeout=20)
        elapsed = time.perf_counter_ns() - start
        assert (result.returncode == 0) == valid, (name, result.returncode, result.stdout, result.stderr)
        diagnostic = result.stderr if result.stderr else result.stdout
        diagnostic = " ".join(diagnostic.split())
        assert not reason or reason in diagnostic, (name, diagnostic)
        assert inventory(self.stock) == self.before
        self.results[name] = {"exit": result.returncode, "elapsedNs": elapsed, "reason": reason}

    @staticmethod
    def ready(child, sentinel):
        lines = queue.Queue(maxsize=1)

        def reader():
            lines.put(child.stdout.readline())

        threading.Thread(target=reader, daemon=True).start()
        try:
            line = lines.get(timeout=15)
        except queue.Empty as exc:
            raise AssertionError("fixture rendezvous timed out") from exc
        assert line.strip() == sentinel, f"unexpected sentinel: {line!r}"

    def cut(self, action, payload=None):
        argv = self.argv(action, payload)
        argv += ["-SyntheticOnly", "-FixturePause", action.lower()]
        snapshot = self.pointer.read_bytes()
        start = time.perf_counter_ns()
        popen_kwargs = {"start_new_session": True} if os.name != "nt" else {}
        with subprocess.Popen(
            argv, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, errors="replace", **popen_kwargs
        ) as child:
            try:
                self.ready(child, "FIXTURE_READY_BEFORE_COMMIT")
            finally:
                kill_process(child)
                assert child.wait(timeout=8) != 0
        assert self.pointer.read_bytes() == snapshot and inventory(self.stock) == self.before
        elapsed = time.perf_counter_ns() - start
        self.results[f"interrupted-{action.lower()}"] = {"exit": child.returncode, "elapsedNs": elapsed}

    def lease(self):
        encoded = base64.b64encode(str(self.lock).encode("utf-8")).decode("ascii")
        code = (
            "$ProgressPreference='SilentlyContinue'; "
            f"$p=[Text.Encoding]::UTF8.GetString([Convert]::FromBase64String('{encoded}')); "
            "$l=[IO.File]::Open($p,'Open','ReadWrite','None'); "
            "try { Write-Output READY; [Console]::Out.Flush(); Start-Sleep -Seconds 20 } finally { $l.Dispose() }"
        )
        args = [self.engine, "-NoProfile", "-NonInteractive", "-Command", code]
        popen_kwargs = {"start_new_session": True} if os.name != "nt" else {}
        with subprocess.Popen(
            args, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, errors="replace", **popen_kwargs
        ) as child:
            try:
                self.ready(child, "READY")
                previous = self.pointer.read_bytes()
                self.run("exclusive-lease-held", "Rollback", valid=False, reason="being used")
                assert self.pointer.read_bytes() == previous
            finally:
                kill_process(child)
                child.wait(timeout=8)

    def seed_crash_residuals(self):
        stage_dir = self.root / ("stage-" + secrets.token_hex(16))
        (stage_dir / "tools").mkdir(parents=True)
        stage_file = stage_dir / "tools" / "partial.txt"
        stage_file.write_text("partial", encoding="ascii")
        os.chmod(stage_file, stat.S_IREAD)
        commit_file = self.root / ("commit-" + secrets.token_hex(16))
        commit_file.write_text("stale|commit", encoding="ascii")
        os.chmod(commit_file, stat.S_IREAD)
        old_file = self.root / ("old-" + secrets.token_hex(16))
        old_file.write_text("stale|old", encoding="ascii")
        os.chmod(old_file, stat.S_IREAD)
        assert len(transient_entries(self.root)) == 3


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
    try:
        member.symlink_to(new[0] / "tools/a.txt")
    except OSError:
        if os.name != "nt":
            raise
        (link[0] / "tools").rmdir()
        subprocess.run(
            ["cmd", "/c", "mklink", "/J", str(link[0] / "tools"), str(new[0] / "tools")],
            check=True, capture_output=True, text=True,
        )
    fix.run("symlink", "Install", link, valid=False, reason="Links and reparse nodes")
    fix.run("unapproved", "Install", (new[0], "f" * 64), valid=False, reason="Unapproved or damaged")


def verify_idempotent_zero_residual_cycle(fix, pkg):
    fix.run("cycle-install-1", "Install", pkg)
    assert transient_entries(fix.root) == []
    after_first = inventory(fix.root)
    fix.run("cycle-install-2-idempotent", "Install", pkg, reason="idempotent")
    assert inventory(fix.root) == after_first and transient_entries(fix.root) == []
    fix.run("cycle-rollback-1", "Rollback")
    assert not fix.pointer.exists()
    assert transient_entries(fix.root) == [] and release_entries(fix.root) == []
    assert inventory(fix.root) == fix.initial_deploy
    fix.run("cycle-rollback-2-idempotent", "Rollback", reason="idempotent")
    assert not fix.pointer.exists()
    assert transient_entries(fix.root) == [] and release_entries(fix.root) == []
    assert inventory(fix.root) == fix.initial_deploy


def verify_upgrade_and_rollback(fix, old, new, startup):
    old_tree = fix.root / ("release-" + old[1])
    new_tree = fix.root / ("release-" + new[1])
    original_release = inventory(old_tree)
    fix.cut("Install", new)
    assert new_tree.is_dir() and fix.pointer.read_bytes() == startup
    fix.seed_crash_residuals()
    orphan_member = new_tree / "tools/a.txt"
    original_orphan = orphan_member.read_bytes()
    orphan_member.write_text("damaged orphan", encoding="ascii")
    fix.run("corrupt-orphan", "Install", new, valid=False, reason="Incomplete or damaged member.")
    assert transient_entries(fix.root) == []
    assert orphan_member.read_text(encoding="ascii") == "damaged orphan"
    assert fix.pointer.read_bytes() == startup
    orphan_member.write_bytes(original_orphan)
    fix.run("resume-install", "Install", new)
    assert fix.pointer.read_text(encoding="ascii") == new[1] + "|" + old[1]
    assert transient_entries(fix.root) == []
    recovery_snapshot = fix.pointer.read_bytes()
    old_payload = old_tree / "tools/a.txt"
    original_bytes = old_payload.read_bytes()
    old_payload.write_text("corrupt", encoding="ascii")
    fix.run("corrupt-previous", "Rollback", valid=False, reason="Incomplete or damaged member.")
    assert fix.pointer.read_bytes() == recovery_snapshot
    old_payload.write_bytes(original_bytes)
    fix.lease()
    fix.cut("Rollback")
    fix.seed_crash_residuals()
    fix.run("resume-rollback-retain", "Rollback", extra_args=["-RetainReleases"])
    assert fix.pointer.read_bytes() == startup and inventory(old_tree) == original_release
    assert transient_entries(fix.root) == []
    assert new_tree.is_dir() and sha(new_tree / "manifest.tsv") == new[1]
    fix.run("reinstall-new-for-corrupt-current", "Install", new)
    assert fix.pointer.read_text(encoding="ascii") == new[1] + "|" + old[1]
    new_payload = new_tree / "tools/a.txt"
    raw_new = bytearray(new_payload.read_bytes())
    raw_new[0] ^= 0x01
    new_payload.write_bytes(bytes(raw_new))
    fix.run("corrupt-current-rollback", "Rollback")
    assert fix.pointer.read_text(encoding="ascii") == old[1] + "|-"
    assert inventory(old_tree) == original_release
    assert transient_entries(fix.root) == [] and release_entries(fix.root) == [old_tree.name]
    assert not new_tree.exists()


def scenario(fix):
    old = fix.package("version-old", "old content")
    new = fix.package("version-new", "new content")
    fix.run("real-activation-blocked", "Install", old, valid=False, synthetic=False, reason="No real activation")
    verify_idempotent_zero_residual_cycle(fix, old)
    fix.run("old-install", "Install", old)
    startup, baseline = fix.pointer.read_bytes(), inventory(fix.root)
    faults(fix, new)
    assert inventory(fix.root) == baseline and transient_entries(fix.root) == []
    verify_upgrade_and_rollback(fix, old, new, startup)
    fix.run("rollback-to-empty-zero-residual", "Rollback")
    assert not fix.pointer.exists()
    assert transient_entries(fix.root) == [] and release_entries(fix.root) == []
    assert inventory(fix.root) == fix.initial_deploy
    assert inventory(fix.stock) == fix.before
    ps_version = subprocess.check_output(
        [fix.engine, "-NoProfile", "-NonInteractive", "-Command", "$PSVersionTable.PSVersion.ToString()"],
        text=True, errors="replace", timeout=15,
    ).strip()
    return {
        "scope": f"{platform.system()} {fix.engine} ({ps_version}) synthetic local directory only",
        "engine": fix.engine,
        "powershellVersion": ps_version,
        "zeroResidualDeployDiff": len(set(inventory(fix.root).items()) ^ set(fix.initial_deploy.items())),
        "transientResiduals": transient_entries(fix.root),
        "releaseResiduals": release_entries(fix.root),
        "stockBefore": fix.before,
        "stockAfter": inventory(fix.stock),
        "checks": fix.results,
    }


def main():
    if not __debug__:
        raise SystemExit("Run with Python checks enabled.")
    parser = argparse.ArgumentParser(description="Verify zenith-sidecar.ps1 transactional safety and idempotency.")
    parser.add_argument("--engine", choices=("powershell", "pwsh"), default="pwsh")
    parser.add_argument("scratch", nargs="?", type=Path, default=None)
    args = parser.parse_args()
    scratch_dir = None
    if args.scratch is not None:
        scratch = args.scratch.resolve(strict=True)
        if not scratch.is_dir() or any(scratch.iterdir()):
            raise SystemExit("Scratch directory must be empty.")
        scratch_dir = scratch
    with tempfile.TemporaryDirectory(prefix="owned-fixture-", dir=scratch_dir) as scratch_run:
        print(json.dumps(scenario(Fixture(Path(scratch_run), engine=args.engine)), indent=2))


if __name__ == "__main__":
    main()
