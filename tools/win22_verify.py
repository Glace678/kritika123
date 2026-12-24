"""【模块职责】Win11 下一键重新构建并运行可独立重现的 Phase 22 验证，不把未执行项记为通过。
【上游入口与下游输出】WIN11_ONECLICK_VERIFY.ps1 → 一次一目录，含每步命令、退出码、耗时及 JSON。
【不变量】只在新验证目录写输出；不改原客户端，不登录线上，不推送，不终止既有进程。
【安全修改指南】只有生成本次可信证据才能提升状态；快速模式、离线模拟、缺少 3D 资产须明确标记。
"""

import argparse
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
import time
import zipfile
from win22_verify_time_room import launcher_ui, time_room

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


class Run:
    def __init__(self, args):
        self.root = args.workspace.resolve(strict=True)
        self.client = self.root / "kritika123"
        self.server = self.root / "kritika_zero"
        self.catalog = args.catalog.resolve(strict=True)
        self.out = args.output.resolve()
        if not self.out.is_relative_to(self.root / "p22-validation") or self.out.exists():
            raise ValueError("Select a new directory under Workspace/p22-validation")
        self.out.mkdir(parents=True)
        self.quick = args.quick
        self.initial_heads = {}
        self.final_heads = {}
        self.started_utc = datetime.now(timezone.utc).isoformat()
        self.finished_utc = None
        self.run_state = "running"
        self.steps = []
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
                    cmd, cwd=cwd or self.client, stdout=out, stderr=err, timeout=timeout
                )
            row["returncode"] = result.returncode
        except (OSError, subprocess.TimeoutExpired) as exc:
            row["error"] = type(exc).__name__ + ": " + str(exc)
        row["seconds"] = round(time.perf_counter() - start, 4)
        self.save()
        return row.get("returncode") == 0

    def mark(self, key, state, reason):
        self.status[key].update(status=state, observed=reason)
        self.save()

    def python(self, script, *args):
        return [sys.executable, "-X", "utf8", "-B", script, *args]


def environment(r):
    info = {"windows": os.name == "nt", "host": platform.node(), "systems": {}}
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
    forms = source_manifest(c, "KritikaLauncher.sources")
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
            [
                r.cc,
                *flags,
                "/win32manifest:" + str(c / "KritikaLauncher.manifest"),
                "/out:" + str(r.out / "KritikaLauncher.exe"),
                *forms,
            ],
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


def browser(r):
    if r.quick:
        return
    tools = r.client / "tools"
    npc = r.out / "npc.sqlite"
    if not r.step(
        "W09",
        "npc-index",
        r.python(tools / "kritika_ctl.py", "codex-npcs", "--database-dir", r.catalog, "--output", npc),
        360,
    ):
        r.mark("W09", "failed", "Could not build the optional offline NPC index.")
        return
    classes = r.out / "operator-classes"
    classes.mkdir()
    jar = r.out / "java/server.jar"
    libs = r.server / "app/lib"
    proof = r.server / "server-source/src/test/java/org/jfzr/runtime/p18/SelfPerfHttpWitness.java"
    ok = r.step(
        "W09",
        "operator-build",
        [
            "javac",
            "--release",
            "21",
            "-encoding",
            "UTF-8",
            "-cp",
            str(jar) + ";" + str(libs / "*"),
            "-d",
            classes,
            proof,
        ],
    )
    edge = (
        Path(os.environ.get("ProgramFiles(x86)", "C:/Program Files (x86)"))
        / "Microsoft/Edge/Application/msedge.exe"
    )
    if not ok:
        r.mark("W09", "failed", "Operator witness did not compile.")
        return
    samples = sample_edge(r, tools, jar, libs, npc, edge, classes)
    if samples is None:
        r.mark("W09", "failed", "Real Edge workflow did not finish; see logs.")
        return
    r.mark(
        "W09",
        "partial" if samples[-1] <= 0.08 else "failed",
        {
            "short_p95_ms": samples[0],
            "steady_p95_ms": samples[1],
            "limit_ms": 0.08,
        },
    )


def sample_edge(r, tools, jar, libs, npc, edge, classes):
    samples = []
    for seconds, name in ((0, "short"), (20, "steady")):
        folder = r.out / ("edge-" + name)
        folder.mkdir()
        args = [
            "--java",
            shutil.which("java") or "java",
            "--jar",
            jar,
            "--lib",
            libs,
            "--npc",
            npc,
            "--chromium",
            edge,
            "--folder",
            folder,
            "--test-classes",
            classes,
            "--steady-seconds",
            str(seconds),
        ]
        if not r.step("W09", "edge-" + name, r.python(tools / "p18_perf_browser.py", *args), 180):
            return None
        samples.append(
            json.loads((folder / "browser.json").read_text(encoding="utf8"))["report"]["hud_update_p95_ms"]
        )
    return samples


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--workspace", type=Path, required=True)
    p.add_argument("--catalog", type=Path, required=True)
    p.add_argument("--output", type=Path, required=True)
    p.add_argument("--quick", action="store_true")
    r = Run(p.parse_args())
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
