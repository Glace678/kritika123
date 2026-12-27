"""【模块职责】Win11 下一键重新构建并运行可独立重现的 Phase 22 验证，不把未执行项记为通过。
【上游入口与下游输出】WIN11_ONECLICK_VERIFY.ps1 → 一次一目录，含每步命令、退出码、耗时及 JSON。
【不变量】只在新验证目录写输出；不改原客户端，不登录线上，不推送，不终止既有进程。
【安全修改指南】只有生成本次可信证据才能提升状态；快速模式、离线模拟、缺少 3D 资产须明确标记。
"""

import argparse
from contextlib import contextmanager
from datetime import datetime, timezone
import json
import math
import os
from pathlib import Path
import platform
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import time
import zipfile
from win22_verify_time_room import browser, launcher_ui, time_room

PENDING = {
    "W01": "environment and working trees",
    "W02": "JDK, Windows forms, GM and MinGW modules",
    "W03": "all seven protocol groups, 18 persisted systems and paired start",
    "W04": "all-page settings save/cancel, original unchanged and visual evidence",
    "W05": "original game foreground shortcut and handle cleanup",
    "W06": "install and restore all requested components; preserve user edits",
    "W07": "every eligible XML, persisted readback and native NTFS prewarm",
    "W08": "physics, native acoustics, decoded 8K still and real x86 address space",
    "W09": "F9 and its measured threshold plus 600-frame rewind and 238-frame IK",
    "W10": "complete original native 3D resource/runtime admission",
}


def repo_git(root, *args):
    return subprocess.check_output(["git", "-C", str(root), *args]).decode("utf8", "replace").strip()


def publish_receipt(temp, target):
    # A Windows viewer can briefly deny replacement. Readers must still see the previous intact receipt.
    for delay in (.02, .04, .08, .16, .32, .48, None):
        try:
            os.replace(temp, target)
            return
        except PermissionError as error:
            if delay is None or getattr(error, "winerror", None) not in (5, 32, 33):
                raise
            time.sleep(delay)


def scratch_parent(parent, workspace, catalog):
    if parent is None:
        return None
    root = parent.resolve(strict=True)
    allowed = Path(tempfile.gettempdir()).resolve()
    if not root.is_dir() or not root.is_relative_to(allowed):
        raise ValueError("--scratch-root must be an existing directory under the process TEMP")
    if any(root.is_relative_to(p.resolve()) for p in (workspace, catalog)):
        raise ValueError("--scratch-root cannot be inside the workspace or the read-only catalog")
    return root


@contextmanager
def selected_process_scratch(parent, workspace, catalog):
    root = scratch_parent(parent, workspace, catalog)
    if root is None:
        yield None
        return
    # Only this freshly allocated private child is removed; never remove the operator's parent.
    with tempfile.TemporaryDirectory(prefix="kritika-p22-", dir=root) as fresh:
        yield Path(fresh)


class Run:
    def __init__(self, args, process_scratch=None):
        self.root = args.workspace.resolve(strict=True)
        self.client = self.root / "kritika123"
        self.server = self.root / "kritika_zero"
        self.catalog = args.catalog.resolve(strict=True)
        self.out = args.output.resolve()
        if not self.out.is_relative_to(self.root / "p22-validation") or self.out.exists():
            raise ValueError("Select a new directory under Workspace/p22-validation")
        self.out.mkdir(parents=True)
        if process_scratch is None:
            process_scratch = self.out / ".owned-process-temp"
            process_scratch.mkdir()
        self.process_temp = process_scratch
        scratch = str(self.process_temp)
        self.child_env = {**os.environ, "TEMP": scratch, "TMP": scratch, "TMPDIR": scratch,
                          "KRITIKA_VERIFY_BROWSER_SCRATCH": scratch}
        self.quick = args.quick
        self.initial_heads = {}
        self.final_heads = {}
        self.started_utc = datetime.now(timezone.utc).isoformat()
        self.finished_utc = None
        self.run_state = "running"
        self.steps = []
        self.blocked_steps = []
        self.status = {k: {"status": "not_run", "required": v} for k, v in PENDING.items()}
        self.cc = Path(os.environ["WINDIR"]) / "Microsoft.NET/Framework/v4.0.30319/csc.exe"

    def all_passed(self):
        completed = not self.quick and self.run_state == "complete"
        return completed and all(gate["status"] == "passed" for gate in self.status.values())

    def save(self):
        receipt = dict(
            utc=datetime.now(timezone.utc).isoformat(),
            hostname=platform.node(),
            platform=platform.platform(),
            quick=self.quick,
            run_state=self.run_state,
            started_utc=self.started_utc,
            finished_utc=self.finished_utc,
            heads=self.initial_heads,
            final_heads=self.final_heads,
            all_gates_passed=self.all_passed(),
            gates=self.status,
            steps=self.steps,
            blocked_steps=self.blocked_steps,
        )
        p = self.out / "verification.json"
        temp = p.with_suffix(".tmp")
        temp.write_text(json.dumps(receipt, ensure_ascii=False, indent=2), encoding="utf8")
        publish_receipt(temp, p)

    def finish(self):
        for label, root in (("server", self.server), ("client", self.client)):
            try:
                self.final_heads[label] = repo_git(root, "rev-parse", "HEAD")
            except (OSError, subprocess.SubprocessError) as error:
                self.steps.append({"step": "final-revision-" + label, "error": str(error)})
        matches = set(self.initial_heads) == {"server", "client"} and self.final_heads == self.initial_heads
        self.run_state = "complete" if matches else "revision_mismatch"
        self.finished_utc = datetime.now(timezone.utc).isoformat()
        self.save()

    def step(self, key, name, cmd, timeout=240, cwd=None):
        row = {"gate": key, "step": name, "argv": [str(v) for v in cmd]}
        self.steps.append(row)
        self.save()
        start = time.perf_counter()
        try:
            with (
                (self.out / (name + ".out")).open("xb") as out,
                (self.out / (name + ".err")).open("xb") as err,
            ):
                result = subprocess.run(
                    cmd, cwd=cwd or self.client, stdout=out, stderr=err, timeout=timeout,
                    env=self.child_env,
                )
            row["returncode"] = result.returncode
        except (OSError, subprocess.TimeoutExpired) as exc:
            row["error"] = type(exc).__name__ + ": " + str(exc)
        row["seconds"] = round(time.perf_counter() - start, 4)
        self.save()
        return row.get("returncode") == 0

    def block(self, gate, dependency, *names):
        for name in names:
            self.blocked_steps.append({"gate": gate, "step": name, "blocked_by": dependency})
        self.save()

    def mark(self, key, state, reason):
        self.status[key].update(status=state, observed=reason)
        self.save()

    def python(self, script, *args):
        return [sys.executable, "-X", "utf8", "-B", script, *args]


def environment(r):
    info = {"windows": os.name == "nt", "host": platform.node(), "systems": {},
            "process_temp": str(r.process_temp), "output": str(r.out)}
    for label, root in (("server", r.server), ("client", r.client)):
        dirty = repo_git(root, "status", "--porcelain").splitlines()
        info["systems"][label] = {
            "commit": repo_git(root, "rev-parse", "HEAD"),
            "branch": repo_git(root, "branch", "--show-current"),
            "dirty_count": len(dirty),
        }
    r.initial_heads = {label: data["commit"] for label, data in info["systems"].items()}
    (r.out / "environment.json").write_text(json.dumps(info, indent=2), encoding="utf8")
    r.mark(
        "W01",
        "partial",
        "Host, actual branch heads and counts recorded. Hardware matrix and clean state separate.",
    )


def business_fixtures(run):
    if run.quick:
        return
    work = run.out / "business-fixtures"
    jar = run.out / "java/server.jar"
    built = any(row.get("step") == "java-build" and row.get("returncode") == 0 for row in run.steps)
    if not built or not jar.is_file():
        run.block("W03", "java-build", "business-fixtures")
        run.mark(
            "W03", "not_run", "No server.jar from a successful build in this run; business cases not executed."
        )
        return
    cli = run.server / "tools/win22_business_fixtures.py"
    if not run.step("W03", "business-fixtures", run.python(cli, "--jar", jar, "--output", work), 160):
        run.mark("W03", "failed", "One or more isolated business regressions failed.")
        return
    receipt = json.loads((work / "receipt.json").read_text(encoding="utf8"))
    run.mark("W03", "partial", {
        "verified": receipt,
        "not_covered": "18 live systems, normal TCP gameplay traffic and startup time.",
    })


def source_manifest(root, name):
    lines = (root / name).read_text(encoding="utf-8-sig").splitlines()
    return [root / line.strip() for line in lines if line.strip()]


def build(r):
    c = r.client / "kritika_test/tools"
    flags = [
        "/nologo",
        "/optimize+",
        "/langversion:5",
        "/platform:x86",
        "/target:winexe",
        "/codepage:65001",
        "/r:System.Windows.Forms.dll",
        "/r:System.Drawing.dll",
        "/r:System.Xml.dll",
        "/r:System.Management.dll",
    ]
    bits = []
    jar = r.out / "java"
    bits.append(
        r.step("W02", "java-build", r.python(r.server / "server-source/build.py", "--build-dir", jar), 420)
    )
    if bits[-1]:
        with zipfile.ZipFile(jar / "server.jar") as z:
            bits.append(
                "org/jfzr/ServerEntry.class" in z.namelist()
                and "RecoveryRegression.class" not in z.namelist()
            )
    bits.append(
        r.step(
            "W02",
            "launcher-build",
            ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File",
             c / "build-native-launcher.ps1", "-OutputDirectory", r.out],
        )
    )
    bits.append(
        r.step(
            "W02",
            "gm-build",
            [
                r.cc,
                *flags,
                "/r:System.Web.Extensions.dll",
                "/out:" + str(r.out / "KritikaGM.exe"),
                *source_manifest(r.client / "gm_app", "KritikaGM.sources"),
            ],
        )
    )
    bits.append(
        r.step(
            "W02", "mingw-build", r.python(r.client / "tools/win22_native_build.py", r.out / "native"), 720
        )
    )
    r.mark(
        "W02",
        "passed" if all(bits) else "failed",
        "Fresh compilation; runtime UI/graphics are separate gates.",
    )


def catalog(r):
    tool = r.client / "kritika_test/tools"
    ok = r.step(
        "W07", "compile-cli-regression", r.python(r.client / "tools/tests_p19/sbf4_manifest_gate.py")
    )
    if r.quick:
        r.mark(
            "W07",
            "partial" if ok else "failed",
            "CLI regression only; full XML explicitly skipped in quick mode.",
        )
        return
    whole = r.step(
        "W07",
        "compile-all-xml",
        r.python(tool / "compile_sbf4.py", "--batch", "--all-xml", "--receipt",
                 r.out / "sbf4-file-receipt.json", r.catalog, r.out / "overlay"),
        7200,
    )
    verified = False
    if whole:
        verified = r.step(
            "W07",
            "read-all-persisted",
            r.python(
                tool / "sbf4_roundtrip_verify.py",
                r.catalog,
                r.out / "overlay",
                "--report",
                r.out / "xml-file-checks.json",
            ),
            7200,
        )
    r.mark(
        "W07",
        "partial" if ok and whole and verified else "failed",
        "Full compile/persisted verification; no original-game NTFS prewarm claim.",
    )


def runtime(r):
    tools = r.client / "tools"
    n = r.out / "native"
    tests = [
        ("frame-heap-native", [n / "world-proof.exe", n / "world.dll", n / "world-counted.dll"]),
        ("frame-heap", r.python(tools / "win22_world_heap.py", n / "world.dll", n / "world-counted.dll")),
        ("geometry", r.python(tools / "win22_geometry_witness.py", n, r.out / "geometry.json")),
        ("hoa16", r.python(tools / "win22_hoa16_witness.py", n / "audio.dll", r.out / "hoa16")),
        ("acoustics", r.python(tools / "win22_acoustic_witness.py", n, r.out / "spatial")),
    ]
    bits = [r.step("W08", name, cmd) for name, cmd in tests]
    x86 = r.out / "address32.exe"
    compiled = r.step(
        "W08",
        "address-build",
        [
            r.cc,
            "/nologo",
            "/platform:x86",
            "/optimize+",
            "/out:" + str(x86),
            tools / "Win22AddressSpaceProbe.cs",
        ],
    )
    bits.append(compiled and r.step("W08", "address32", [x86]))
    if r.quick:
        r.mark(
            "W08",
            "partial" if all(bits) else "failed",
            "New native fixtures, no 8K or long-running game in quick mode.",
        )
        return
    rendered = r.step(
        "W08",
        "studio8k",
        r.python(tools / "kritika_ctl.py", "studio-still", "--directory", r.out / "8k"),
        720,
    )
    if rendered:
        bits.append(decode_still(r))
    else:
        bits.append(False)
    r.mark(
        "W08",
        "partial" if all(bits) else "failed",
        "Only offline native modules, calibration bitmap and x86 probe. Not a live game or phone.",
    )


def decode_still(r):
    import hashlib
    from PIL import Image

    record = json.loads((r.out / "studio8k.out").read_text(encoding="utf8"))
    p = Path(record["output"])
    if p.resolve().parent != (r.out / "8k").resolve():
        return False
    with Image.open(p) as im:
        return (
            im.size == (7680, 4320)
            and hashlib.sha256(im.convert("RGB").tobytes()).hexdigest() == record["rgbSha256"]
        )


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--workspace", type=Path, required=True)
    p.add_argument("--catalog", type=Path, required=True)
    p.add_argument("--output", type=Path, required=True)
    p.add_argument("--quick", action="store_true")
    p.add_argument("--scratch-root", type=Path, help="Existing directory under TEMP for private child processes")
    args = p.parse_args()
    with selected_process_scratch(args.scratch_root, args.workspace, args.catalog) as scratch:
        return run_checks(Run(args, scratch))


def run_checks(r):
    r.save()
    for action in (environment, build, business_fixtures, launcher_ui, catalog, runtime, browser, time_room):
        try:
            action(r)
        except (ValueError, KeyError, ImportError, OSError, subprocess.SubprocessError) as exc:
            r.steps.append({"step": action.__name__, "error": str(exc)})
            r.save()
    r.finish()
    print(r.out / "verification.json")
    print("Exit 2 means at least one full gate is failed, partial or not run. No implicit acceptance.")
    return 0 if r.all_passed() else 2


if __name__ == "__main__":
    raise SystemExit(main())
