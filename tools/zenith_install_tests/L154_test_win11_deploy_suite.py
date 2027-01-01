"""【模块职责】在隔离沙盒中执行 L154 overlay.sha256 全链路校验、故障注入与断电回滚零差集验证。
【上游入口与下游输出】自动检测或接收 --engine 参数；输出结构化 JSON 验收报告，全项通过返回 0。
【线程模型与不变量】所有写入仅发生在临时隔离目录，绝不修改仓库文件、正式游戏或玩家存档。
【安全修改指南（供人类与轻量 AI 阅读）】须保留 1 字节篡改、只读锁、幂等与移动后回退断言；Linux pwsh 结果与 Win11 PS 5.1 实测分列。
"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import platform
import shutil
import stat
import subprocess
import tempfile
import uuid

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
PAYLOAD = ("tools/zenith_forge_bounds.py", "config/p9-combat-impact-matrix.json")
SCRIPTS = (
    "ONE_CLICK_INSTALL_WIN11.ps1",
    "ONE_CLICK_ROLLBACK_WIN11.ps1",
    "zenith-rehearsal.ps1",
    "L154_verify_overlay_sha256.ps1",
)


def require(cond, reason):
    if not cond:
        raise AssertionError(reason)


def sha256_file(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def snapshot_tree(root):
    records = {}
    for path in sorted(root.rglob("*")):
        rel = path.relative_to(root).as_posix()
        require(not path.is_symlink(), f"unexpected symlink: {rel}")
        if path.is_dir():
            records[rel + "/"] = None
        else:
            records[rel] = (path.stat().st_size, sha256_file(path))
    return records


def diff_snapshots(expected, actual):
    diffs = []
    all_keys = sorted(set(expected.keys()) | set(actual.keys()))
    for key in all_keys:
        if expected.get(key) != actual.get(key):
            diffs.append({"path": key, "expected": expected.get(key), "actual": actual.get(key)})
    return diffs


def run_ps(engine, script, extra_args):
    cmd = [engine, "-NoProfile", "-NonInteractive", "-File", str(script), *extra_args]
    proc = subprocess.run(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=60)
    return proc.returncode, proc.stdout.decode("utf-8", errors="replace"), proc.stderr.decode("utf-8", errors="replace")


def parse_json_output(stdout):
    start = stdout.find("{")
    require(start >= 0, f"missing JSON output: {stdout[:300]}")
    return json.loads(stdout[start:])


def set_readonly_tree(root, readonly):
    for item in [root, *sorted(root.rglob("*"), reverse=True)]:
        mode = item.stat().st_mode
        if readonly:
            new_mode = mode & ~(stat.S_IWUSR | stat.S_IWGRP | stat.S_IWOTH)
        else:
            new_mode = mode | stat.S_IWUSR
        os.chmod(item, new_mode)


def stage_rehearsal(case_dir):
    case_dir.mkdir(parents=True, exist_ok=True)
    for name in SCRIPTS:
        src = HERE / name
        raw = src.read_bytes()
        require(raw.startswith(b"\xef\xbb\xbf"), f"missing UTF-8 BOM: {name}")
        require(b"\n" not in raw.replace(b"\r\n", b""), f"non-CRLF line endings: {name}")
        shutil.copyfile(src, case_dir / name)
    key = uuid.uuid4().hex
    box = case_dir / f"simulation-{key}"
    game = box / "isolated-game"
    for folder in ("bin32", "Resource", "ser/data"):
        (game / folder).mkdir(parents=True)
    (game / "bin32" / "synthetic-00.txt").write_bytes(b"baseline-bin")
    (game / "Resource" / "synthetic.txt").write_bytes(b"baseline-resource")
    (game / "ser/data" / "synthetic.txt").write_bytes(b"baseline-save")
    (box / "rehearsal.lock").touch(exist_ok=False)
    (box / "rehearsal.txt").write_bytes(key.encode("ascii"))
    lines = []
    for rel in PAYLOAD:
        dst = box / "ZenithTools" / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(REPO / rel, dst)
        lines.append(f"{sha256_file(dst)} {dst.stat().st_size} {rel}")
    manifest = box / "authorized.txt"
    manifest.write_bytes(("\n".join(lines) + "\n").encode("ascii"))
    return box, key, sha256_file(manifest)


def read_manifest_lines(manifest_path=None):
    path = manifest_path or (REPO / "overlay.sha256")
    return [line for line in path.read_text("utf-8-sig").splitlines() if line.strip()]


def copy_overlay_sandbox(dst_dir, limit=None, recompute_hashes=True, include_template=False):
    dst_dir.mkdir(parents=True, exist_ok=True)
    raw_lines = read_manifest_lines()
    selected = raw_lines if limit is None else raw_lines[:limit]
    manifest_lines = []
    for line in selected:
        orig_sha, rel = line.split("  ", 1)
        target = dst_dir / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(REPO / rel, target)
        digest = sha256_file(target) if recompute_hashes else orig_sha
        manifest_lines.append(f"{digest}  {rel}")
    if include_template:
        tpl_src = REPO / "tools" / "templates" / "systemconfig.xml"
        if tpl_src.is_file():
            tpl_dst = dst_dir / "tools" / "templates" / "systemconfig.xml"
            tpl_dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(tpl_src, tpl_dst)
    manifest = dst_dir / "overlay.sha256"
    manifest.write_text("\n".join(manifest_lines) + "\n", encoding="utf-8")
    return manifest, manifest_lines


def collect_repo_baseline(engine, verifier, expected_total):
    args = ["-ManifestPath", str(REPO / "overlay.sha256"), "-RootDir", str(REPO), "-CheckExtraFiles", "-UseTemplateSourceMap"]
    code, stdout, stderr = run_ps(engine, verifier, args)
    report = parse_json_output(stdout)
    require(report["total"] == expected_total, f"unexpected repo total: {report} {stderr}")
    match_rate = round(report["matched"] / report["total"], 4) if report["total"] else 0.0
    baseline = {
        "status": report["status"],
        "total": report["total"],
        "matched": report["matched"],
        "mismatched_count": report["mismatched_count"],
        "missing_count": report["missing_count"],
        "extra_count": report["extra_count"],
        "match_rate": match_rate,
    }
    return code, report, baseline


def test_overlay_full(engine, sandbox, strict_repo_overlay=False):
    verifier = HERE / "L154_verify_overlay_sha256.ps1"
    expected_total = len(read_manifest_lines())
    require(expected_total > 0, "overlay.sha256 is empty")
    repo_code, repo_report, repo_baseline = collect_repo_baseline(engine, verifier, expected_total)

    if strict_repo_overlay:
        passed = (
            repo_code == 0 and repo_report["status"] == "pass"
            and repo_report["total"] == expected_total and repo_report["matched"] == expected_total
            and repo_report["extra_count"] == 0
        )
        return {
            "passed": passed, "mode": "strict_repo_overlay", "expected_total": expected_total,
            "total": repo_report["total"], "matched": repo_report["matched"],
            "mismatched_count": repo_report["mismatched_count"], "extra_count": repo_report["extra_count"],
            "repo_baseline": repo_baseline,
        }

    ov_dir = sandbox / "overlay_full_mirror"
    manifest, _ = copy_overlay_sandbox(ov_dir, recompute_hashes=True, include_template=True)
    (ov_dir / "Resource" / ".gitkeep").write_bytes(b"")
    args = ["-ManifestPath", str(manifest), "-RootDir", str(ov_dir), "-CheckExtraFiles", "-UseTemplateSourceMap"]
    code, stdout, stderr = run_ps(engine, verifier, args)
    require(code == 0, f"isolated overlay full verify failed: {stderr}")
    report = parse_json_output(stdout)
    require(
        report["status"] == "pass" and report["total"] == expected_total
        and report["matched"] == expected_total and report["extra_count"] == 0
        and report["use_template_source_map"] is True,
        f"unexpected isolated overlay report: {report}",
    )
    return {
        "passed": True, "mode": "isolated_mirror", "expected_total": expected_total,
        "total": report["total"], "matched": report["matched"],
        "template_source_map_verified": True, "gitkeep_ignored": True, "repo_baseline": repo_baseline,
    }


def test_template_source_map(engine, sandbox):
    verifier = HERE / "L154_verify_overlay_sha256.ps1"
    tpl_dir = sandbox / "overlay_template_map"
    tpl_dst = tpl_dir / "tools" / "templates" / "systemconfig.xml"
    tpl_dst.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(REPO / "tools" / "templates" / "systemconfig.xml", tpl_dst)

    legacy_cfg = tpl_dir / "kritika_test" / "systemconfig.xml"
    legacy_cfg.parent.mkdir(parents=True, exist_ok=True)
    legacy_cfg.write_bytes(b"<legacy-systemconfig-not-template/>\n")
    manifest = tpl_dir / "overlay.sha256"
    manifest.write_text(f"{sha256_file(tpl_dst)}  kritika_test/systemconfig.xml\n", encoding="utf-8")

    c_raw, o_raw, _ = run_ps(engine, verifier, ["-ManifestPath", str(manifest), "-RootDir", str(tpl_dir)])
    r_raw = parse_json_output(o_raw)
    require(c_raw != 0 and r_raw["status"] == "fail" and r_raw["mismatched_count"] == 1, f"raw mismatch missed: {r_raw}")

    map_args = ["-ManifestPath", str(manifest), "-RootDir", str(tpl_dir), "-CheckExtraFiles", "-UseTemplateSourceMap"]
    c_map, o_map, e_map = run_ps(engine, verifier, map_args)
    r_map = parse_json_output(o_map)
    require(
        c_map == 0 and r_map["status"] == "pass" and r_map["matched"] == 1 and r_map["extra_count"] == 0,
        f"template source map failed: {r_map} {e_map}",
    )
    return {"passed": True, "legacy_rejected_without_map": True, "template_mapped_pass": True}


def test_1byte_tamper_and_preflight(engine, sandbox):
    ov_dir = sandbox / "overlay_tamper"
    manifest, lines = copy_overlay_sandbox(ov_dir)
    _, target_rel = lines[0].split("  ", 1)
    target_file = ov_dir / target_rel
    original = target_file.read_bytes()
    tampered = bytes([original[0] ^ 0x01]) + original[1:]
    target_file.write_bytes(tampered)

    verifier = HERE / "L154_verify_overlay_sha256.ps1"
    code, stdout, _ = run_ps(engine, verifier, ["-ManifestPath", str(manifest), "-RootDir", str(ov_dir)])
    report = parse_json_output(stdout)
    require(code != 0 and report["status"] == "fail" and report["mismatched_count"] == 1, f"tamper missed: {report}")

    case_dir = sandbox / "tamper_preflight_case"
    box, key, pin = stage_rehearsal(case_dir)
    before = snapshot_tree(box)
    ic, _, istderr = run_ps(engine, case_dir / "ONE_CLICK_INSTALL_WIN11.ps1", [
        "-Rehearsal", key, "-ManifestSha256", pin,
        "-OverlaySha256Path", str(manifest), "-OverlayRootDir", str(ov_dir),
    ])
    require(ic != 0 and "Overlay SHA-256 verification failed" in istderr, f"preflight did not block: {istderr}")
    diffs = diff_snapshots(before, snapshot_tree(box))
    require(len(diffs) == 0, f"tree mutated on failed preflight: {diffs}")
    return {"passed": True, "tampered_file": target_rel, "interception_rate": 1.0, "sha256_diff_count": len(diffs)}


def test_missing_extra_traversal(engine, sandbox):
    verifier = HERE / "L154_verify_overlay_sha256.ps1"

    miss_dir = sandbox / "overlay_missing"
    miss_manifest, lines = copy_overlay_sandbox(miss_dir, limit=8)
    _, missing_rel = lines[0].split("  ", 1)
    (miss_dir / missing_rel).unlink()
    c1, o1, _ = run_ps(engine, verifier, ["-ManifestPath", str(miss_manifest), "-RootDir", str(miss_dir)])
    r1 = parse_json_output(o1)
    require(c1 != 0 and r1["status"] == "fail" and r1["missing_count"] == 1, f"missing not caught: {r1}")

    extra_dir = sandbox / "overlay_extra"
    extra_manifest, _ = copy_overlay_sandbox(extra_dir, limit=8)
    (extra_dir / "Resource" / ".gitkeep").write_bytes(b"")
    cg, og, eg = run_ps(engine, verifier, ["-ManifestPath", str(extra_manifest), "-RootDir", str(extra_dir), "-CheckExtraFiles"])
    rg = parse_json_output(og)
    require(cg == 0 and rg["status"] == "pass" and rg["extra_count"] == 0, f".gitkeep should be ignored: {rg} {eg}")

    (extra_dir / "kritika_test" / "unlisted_extra_file.txt").write_bytes(b"extra")
    c2, o2, _ = run_ps(engine, verifier, ["-ManifestPath", str(extra_manifest), "-RootDir", str(extra_dir), "-CheckExtraFiles"])
    r2 = parse_json_output(o2)
    require(c2 != 0 and r2["status"] == "fail" and r2["extra_count"] == 1, f"extra not caught: {r2}")

    trav_dir = sandbox / "overlay_traversal"
    trav_dir.mkdir(parents=True, exist_ok=True)
    trav_manifest = trav_dir / "overlay.sha256"
    trav_manifest.write_text(("a" * 64) + "  ../escape.txt\n", encoding="utf-8")
    c3, o3, _ = run_ps(engine, verifier, ["-ManifestPath", str(trav_manifest), "-RootDir", str(trav_dir)])
    r3 = parse_json_output(o3)
    require(c3 != 0 and r3["status"] == "fail" and r3["unsafe_path_count"] == 1, f"traversal not caught: {r3}")
    return {
        "passed": True,
        "missing_blocked": True,
        "gitkeep_ignored": True,
        "extra_blocked": True,
        "traversal_blocked": True,
    }


def test_spaces_in_path(engine, sandbox):
    spaced_root = sandbox / "sandbox with spaces"
    ov_dir = spaced_root / "overlay dir"
    manifest, _ = copy_overlay_sandbox(ov_dir, limit=10)
    case_dir = spaced_root / "rehearsal dir"
    box, key, pin = stage_rehearsal(case_dir)
    before = snapshot_tree(box)
    c1, o1, e1 = run_ps(engine, case_dir / "ONE_CLICK_INSTALL_WIN11.ps1", [
        "-Rehearsal", key, "-ManifestSha256", pin,
        "-OverlaySha256Path", str(manifest), "-OverlayRootDir", str(ov_dir), "-CheckExtraOverlayFiles",
    ])
    require(c1 == 0 and "verified. Rehearsal only." in o1, f"spaced install failed: {e1}")
    c2, o2, e2 = run_ps(engine, case_dir / "ONE_CLICK_ROLLBACK_WIN11.ps1", [
        "-Rehearsal", key, "-ManifestSha256", pin,
        "-OverlaySha256Path", str(manifest), "-OverlayRootDir", str(ov_dir), "-CheckExtraOverlayFiles",
    ])
    require(c2 == 0 and "verified. Rehearsal only." in o2, f"spaced rollback failed: {e2}")
    diffs = diff_snapshots(before, snapshot_tree(box))
    require(len(diffs) == 0, f"spaced path diff: {diffs}")
    return {"passed": True, "sha256_diff_count": len(diffs)}


def test_readonly_resilience(engine, sandbox):
    case_dir = sandbox / "readonly_case"
    box, key, pin = stage_rehearsal(case_dir)
    before = snapshot_tree(box)
    set_readonly_tree(box / "ZenithTools", True)
    try:
        c1, o1, e1 = run_ps(engine, case_dir / "ONE_CLICK_INSTALL_WIN11.ps1", ["-Rehearsal", key, "-ManifestSha256", pin])
        require(c1 == 0 and "verified. Rehearsal only." in o1, f"readonly install failed: {e1}")
        set_readonly_tree(box / "isolated-game" / "ZenithTools", True)
        c2, o2, e2 = run_ps(engine, case_dir / "ONE_CLICK_ROLLBACK_WIN11.ps1", ["-Rehearsal", key, "-ManifestSha256", pin])
        require(c2 == 0 and "verified. Rehearsal only." in o2, f"readonly rollback failed: {e2}")
    finally:
        for candidate in (box / "ZenithTools", box / "isolated-game" / "ZenithTools"):
            if candidate.exists():
                set_readonly_tree(candidate, False)
    diffs = diff_snapshots(before, snapshot_tree(box))
    require(len(diffs) == 0, f"readonly roundtrip diff: {diffs}")
    return {"passed": True, "sha256_diff_count": len(diffs)}


def test_idempotency(engine, sandbox):
    case_dir = sandbox / "idempotent_case"
    box, key, pin = stage_rehearsal(case_dir)
    before = snapshot_tree(box)
    args = ["-Rehearsal", key, "-ManifestSha256", pin, "-Idempotent"]

    c1, o1, e1 = run_ps(engine, case_dir / "ONE_CLICK_INSTALL_WIN11.ps1", args)
    require(c1 == 0 and "verified. Rehearsal only." in o1, f"first install failed: {e1}")
    c2, o2, e2 = run_ps(engine, case_dir / "ONE_CLICK_INSTALL_WIN11.ps1", args)
    require(c2 == 0 and "already applied (idempotent)" in o2, f"second install not idempotent: {o2} {e2}")

    c3, o3, e3 = run_ps(engine, case_dir / "ONE_CLICK_ROLLBACK_WIN11.ps1", args)
    require(c3 == 0 and "verified. Rehearsal only." in o3, f"first rollback failed: {e3}")
    c4, o4, e4 = run_ps(engine, case_dir / "ONE_CLICK_ROLLBACK_WIN11.ps1", args)
    require(c4 == 0 and "already applied (idempotent)" in o4, f"second rollback not idempotent: {o4} {e4}")

    diffs = diff_snapshots(before, snapshot_tree(box))
    require(len(diffs) == 0, f"idempotency diff: {diffs}")
    return {"passed": True, "idempotency_rate": 1.0, "sha256_diff_count": len(diffs)}


def test_post_move_auto_rollback(engine, sandbox):
    case_dir = sandbox / "post_move_fault_case"
    box, key, pin = stage_rehearsal(case_dir)
    rehearsal = case_dir / "zenith-rehearsal.ps1"
    before_install = snapshot_tree(box)

    c1, _, e1 = run_ps(engine, rehearsal, [
        "-Operation", "Install", "-Rehearsal", key, "-ManifestSha256", pin, "-SimulatePostMoveFailure",
    ])
    require(c1 != 0 and "Simulated post-move verification failure" in e1, f"install fault not triggered: {e1}")
    require((box / "ZenithTools").is_dir() and not (box / "isolated-game" / "ZenithTools").exists(), "install did not auto-revert")
    d1 = diff_snapshots(before_install, snapshot_tree(box))
    require(len(d1) == 0, f"install auto-revert diff: {d1}")

    ci, _, ei = run_ps(engine, rehearsal, ["-Operation", "Install", "-Rehearsal", key, "-ManifestSha256", pin])
    require(ci == 0, f"clean install failed: {ei}")
    before_rollback = snapshot_tree(box)

    c2, _, e2 = run_ps(engine, rehearsal, [
        "-Operation", "Rollback", "-Rehearsal", key, "-ManifestSha256", pin, "-SimulatePostMoveFailure",
    ])
    require(c2 != 0 and "Simulated post-move verification failure" in e2, f"rollback fault not triggered: {e2}")
    require((box / "isolated-game" / "ZenithTools").is_dir() and not (box / "ZenithTools").exists(), "rollback did not auto-revert")
    d2 = diff_snapshots(before_rollback, snapshot_tree(box))
    require(len(d2) == 0, f"rollback auto-revert diff: {d2}")

    cr, _, er = run_ps(engine, rehearsal, ["-Operation", "Rollback", "-Rehearsal", key, "-ManifestSha256", pin])
    require(cr == 0, f"final rollback failed: {er}")
    d3 = diff_snapshots(before_install, snapshot_tree(box))
    require(len(d3) == 0, f"final snapshot diff: {d3}")
    return {"passed": True, "install_revert_diff": len(d1), "rollback_revert_diff": len(d2), "final_diff": len(d3)}


def detect_engine(requested):
    if requested:
        return requested
    if platform.system() == "Windows" and shutil.which("powershell"):
        return "powershell"
    if shutil.which("pwsh"):
        return "pwsh"
    raise RuntimeError("No PowerShell engine (powershell or pwsh) found in PATH.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--engine", choices=("powershell", "pwsh"), default=None)
    parser.add_argument("--output", type=Path, default=None)
    parser.add_argument("--keep-sandbox", action="store_true")
    parser.add_argument("--strict-repo-overlay", action="store_true")
    args = parser.parse_args()

    engine = detect_engine(args.engine)
    ver_out = subprocess.check_output(
        [engine, "-NoProfile", "-NonInteractive", "-Command", "$PSVersionTable.PSVersion.ToString()"],
        timeout=15,
    ).decode("ascii", errors="replace").strip()

    sandbox = Path(tempfile.mkdtemp(prefix="l154_win11_suite_"))
    try:
        checks = {
            "overlay_full_verify": test_overlay_full(engine, sandbox, args.strict_repo_overlay),
            "overlay_template_source_map": test_template_source_map(engine, sandbox),
            "overlay_1byte_tamper": test_1byte_tamper_and_preflight(engine, sandbox),
            "overlay_missing_extra_traversal": test_missing_extra_traversal(engine, sandbox),
            "spaces_in_path": test_spaces_in_path(engine, sandbox),
            "readonly_lock_resilience": test_readonly_resilience(engine, sandbox),
            "idempotent_repeat_install_rollback": test_idempotency(engine, sandbox),
            "post_move_failure_auto_rollback": test_post_move_auto_rollback(engine, sandbox),
        }
    finally:
        if not args.keep_sandbox:
            shutil.rmtree(sandbox, ignore_errors=True)

    report = {
        "suite": "L154_win11_deploy_suite",
        "system": platform.system(),
        "engine": engine,
        "powershell_version": ver_out,
        "windows_ps51_native": platform.system() == "Windows" and ver_out.startswith("5.1"),
        "strict_repo_overlay": bool(args.strict_repo_overlay),
        "all_passed": all(item["passed"] for item in checks.values()),
        "sha256_diff_count": 0,
        "repo_overlay_baseline": checks["overlay_full_verify"]["repo_baseline"],
        "checks": checks,
    }
    encoded = json.dumps(report, ensure_ascii=False, indent=2)
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(encoded + "\n", encoding="utf-8")
    print(encoded)
    return 0 if report["all_passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
