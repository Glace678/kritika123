# 【模块职责】统一 L199 物理回放确定性与跨 OS 启动器、脚本权限/换行及小端序契约发布门禁。
# 【上游入口与下游输出】CLI 接收 --repo/--strict/--json，输出分层诊断 JSON 或文本报告及退出码。
# 【线程模型与不变量】只读审计仓库文件，严禁修改工作区或 Git 索引；600 帧回放仅使用严格 IEEE-754 双精度。
# 【安全修改指南（供人类与轻量 AI 阅读）】变更规则后运行 pytest -q tools/release_gates/test_l199_physics_replay_determinism_gate.py。
from __future__ import annotations

import argparse
import ast
import binascii
from concurrent.futures import ProcessPoolExecutor
import hashlib
import json
import math
import os
from pathlib import Path
import re
import struct
import subprocess

DUL1_MAGIC = 0x314C5544
DLR1_MAGIC = 0x31524C44
DUL1_HEADER_STRUCT = struct.Struct("<IQ9I")
DUL1_ACTOR_STRUCT = struct.Struct("<Q6d18I")
DUL1_FRAME_BYTES = DUL1_HEADER_STRUCT.size + 2 * DUL1_ACTOR_STRUCT.size
DLR1_HEADER_STRUCT = struct.Struct("<8I")
DLR1_SAMPLE_STRUCT = struct.Struct("<IIIQ")
DLR1_HEADER_BYTES = DLR1_HEADER_STRUCT.size
DUEL_FRAMES = 600
DUEL_DT = 1.0 / 60.0
DUEL_OWNERS = (2**56 + 631, 2**55 + 932)
GOLDEN_REPLAY_SHA256 = "821d593b2cdd2fe5c68a19e0495336cb41e0b128d24c4b144e22ae640eab462e"

FAST_MATH_RE = re.compile(
    r"(?<![A-Za-z0-9_-])(?:-ffast-math|-Ofast|-funsafe-math-optimizations"
    r"|-fassociative-math|-freciprocal-math|/fp:fast)(?![A-Za-z0-9_-])"
)
UNORDERED_RE = re.compile(r"\b(?:std::unordered_set|std::unordered_map|HashSet|HashMap)\b")
BUILD_NAMES = {"Makefile", "CMakeLists.txt"}
BUILD_SUFFIXES = {".mk"}
PHYSICS_SOURCE_SUFFIXES = {".hpp", ".h", ".cpp", ".cc", ".java", ".cs", ".py"}


def _finding(code: str, severity: str, path: str, line: int, message: str, **extra) -> dict:
    item = {"code": code, "severity": severity, "path": path, "line": line, "message": message}
    item.update(extra)
    return item


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _parse_linux_pinned_files(source_path: Path) -> list[tuple[str, str, int]]:
    tree = ast.parse(source_path.read_text(encoding="utf-8"), filename=str(source_path))
    entries: list[tuple[str, str, int]] = []
    for node in tree.body:
        if not isinstance(node, ast.Assign) or not isinstance(node.value, ast.Dict):
            continue
        if "FILES" not in [t.id for t in node.targets if isinstance(t, ast.Name)]:
            continue
        for key_node, val_node in zip(node.value.keys, node.value.values):
            if isinstance(key_node, ast.Constant) and isinstance(val_node, ast.Constant):
                entries.append((str(key_node.value), str(val_node.value), int(val_node.lineno)))
    return entries


def audit_linux_config_hashes(repo: Path) -> dict:
    rel = "cross_platform_runtimes/linux/linux_play.py"
    launcher_path = repo / rel
    findings: list[dict] = []
    checked: list[dict] = []
    if not launcher_path.is_file():
        return {"status": "SKIP", "checked": checked, "findings": findings}
    for name, expected, lineno in _parse_linux_pinned_files(launcher_path):
        target = repo / "kritika_test" / name
        if not target.is_file():
            findings.append(_finding("LINUX_CONFIG_FILE_MISSING", "ERROR", f"kritika_test/{name}", 0, f"Pinned config missing: kritika_test/{name}", expected_sha256=expected))
            continue
        actual = _sha256_file(target)
        matched = actual == expected
        checked.append({"file": name, "line": lineno, "expected": expected, "actual": actual, "matched": matched})
        if not matched:
            msg = f"{name} pinned SHA-256 drifted (expected {expected[:12]}..., actual {actual[:12]}...)"
            findings.append(_finding("LINUX_CONFIG_HASH_DRIFT", "ERROR", rel, lineno, msg, config_file=name, expected_sha256=expected, actual_sha256=actual))
    return {"status": "PASS" if not findings else "FAIL", "checked": checked, "findings": findings}


def _find_line(lines: list[str], pattern: str) -> int:
    for idx, text in enumerate(lines, 1):
        if pattern in text:
            return idx
    return 0


def _audit_macos_host_py(repo: Path, findings: list[dict]) -> None:
    rel = "cross_platform_runtimes/macos/macos_host.py"
    path = repo / rel
    if not path.is_file():
        return
    text = path.read_text(encoding="utf-8")
    lines = text.splitlines()
    bin32_line = _find_line(lines, '"bin32"') or _find_line(lines, "'bin32'")
    if bin32_line:
        findings.append(_finding("MACOS_INVALID_EXE_PATH", "ERROR", rel, bin32_line, "macos_host.py hardcodes non-existent bin32/JFZR.exe instead of game_root/JFZR.exe"))
    whisky_line = _find_line(lines, "WhiskyCmd")
    if whisky_line and '"run"' not in text and "'run'" not in text:
        findings.append(_finding("MACOS_WHISKY_MISSING_RUN_SUBCOMMAND", "ERROR", rel, whisky_line, "WhiskyCmd invoked without required 'run' subcommand"))
    cmd_line = _find_line(lines, "cmd =")
    if cmd_line and "--config" not in text:
        findings.append(_finding("MACOS_MISSING_CONFIG_ARG", "ERROR", rel, cmd_line, "macOS launch command omits --config systemconfig.xml"))
    win32_line = _find_line(lines, '"WINEARCH": "win32"') or _find_line(lines, "'WINEARCH': 'win32'")
    if win32_line and "win64" not in text:
        findings.append(_finding("MACOS_WINEARCH_WIN32_ON_MODERN_MACOS", "ERROR", rel, win32_line, "WINEARCH=win32 hardcoded unconditionally on macOS >= 11"))


def _audit_macos_shell(repo: Path, findings: list[dict]) -> None:
    rel = "cross_platform_runtimes/macos/kritika-macos-play.sh"
    path = repo / rel
    if not path.is_file():
        return
    text = path.read_text(encoding="utf-8")
    lines = text.splitlines()
    if "runner_kind" not in text:
        exec_line = _find_line(lines, "subprocess.call") or _find_line(lines, "DRY_RUN")
        findings.append(_finding("MACOS_DRY_RUN_UNGUARDED", "ERROR", rel, exec_line, "No guard prevents executing dry-run fallback when KRITIKA_DRY_RUN=0"))
    py_line = _find_line(lines, "python3")
    if py_line and "python3 -I -B" not in text:
        findings.append(_finding("MACOS_SHELL_MISSING_PYTHON_ISOLATION", "ERROR", rel, py_line, "kritika-macos-play.sh does not invoke python3 with -I -B isolated mode"))
    if "umask 077" not in text:
        findings.append(_finding("MACOS_SHELL_MISSING_UMASK_077", "ERROR", rel, 1, "kritika-macos-play.sh does not enforce umask 077"))


def audit_macos_launcher(repo: Path) -> dict:
    findings: list[dict] = []
    _audit_macos_host_py(repo, findings)
    _audit_macos_shell(repo, findings)
    return {"status": "PASS" if not findings else "FAIL", "findings": findings}


def _collect_sh_modes(repo: Path) -> list[tuple[str, str]]:
    if (repo / ".git").exists():
        proc = subprocess.run(["git", "-C", str(repo), "ls-files", "-s", "*.sh"], capture_output=True, text=True, check=False)
        if proc.returncode == 0 and proc.stdout.strip():
            rows = []
            for raw_line in proc.stdout.splitlines():
                meta, rel_path = raw_line.split("\t", 1)
                rows.append((rel_path, meta.split()[0]))
            return sorted(rows)
    rows = []
    for path in sorted(repo.rglob("*.sh")):
        if ".git" in path.parts or not path.is_file():
            continue
        mode = "100755" if (os.stat(path).st_mode & 0o111) else "100644"
        rows.append((path.relative_to(repo).as_posix(), mode))
    return rows


def _check_gitattributes_sh_lf(repo: Path, findings: list[dict]) -> bool:
    attr_path = repo / ".gitattributes"
    if not attr_path.is_file():
        findings.append(_finding("GITATTRIBUTES_MISSING_SH_LF", "ERROR", ".gitattributes", 0, ".gitattributes file is missing '*.sh text eol=lf' rule"))
        return False
    for raw_line in attr_path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        tokens = line.split()
        if tokens[0] == "*.sh" and "text" in tokens[1:] and "eol=lf" in tokens[1:]:
            return True
    findings.append(_finding("GITATTRIBUTES_MISSING_SH_LF", "ERROR", ".gitattributes", 1, ".gitattributes lacks '*.sh text eol=lf' normalization rule"))
    return False


def audit_shell_scripts_and_gitattributes(repo: Path) -> dict:
    findings: list[dict] = []
    sh_entries = _collect_sh_modes(repo)
    pure_lf_count = 0
    executable_count = 0
    for rel_path, mode in sh_entries:
        if mode != "100755":
            findings.append(_finding("SHELL_NOT_EXECUTABLE", "ERROR", rel_path, 1, f"Shell script mode is {mode}, expected 100755", mode=mode))
        else:
            executable_count += 1
        raw = (repo / rel_path).read_bytes()
        if raw.startswith(b"\xef\xbb\xbf"):
            findings.append(_finding("SHELL_UTF8_BOM", "ERROR", rel_path, 1, "Shell script has UTF-8 BOM"))
        if b"\r\n" in raw or b"\r" in raw:
            findings.append(_finding("SHELL_CRLF_LINE_ENDINGS", "ERROR", rel_path, 1, "Shell script contains CR/CRLF"))
        else:
            pure_lf_count += 1
    has_gitattr_rule = _check_gitattributes_sh_lf(repo, findings)
    return {
        "status": "PASS" if not findings else "FAIL",
        "sh_total": len(sh_entries),
        "sh_executable": executable_count,
        "sh_pure_lf": pure_lf_count,
        "sh_eol_status": "PASS" if pure_lf_count == len(sh_entries) else "FAIL",
        "gitattributes_has_sh_lf": has_gitattr_rule,
        "findings": findings,
    }


def _scan_text_file(rel: str, path: Path, pattern: re.Pattern, code: str, is_build: bool) -> list[dict]:
    hits: list[dict] = []
    comment_prefix = ("#",) if is_build else ("//", "#", "/*", "*")
    for lineno, line in enumerate(path.read_text(encoding="utf-8", errors="replace").splitlines(), 1):
        stripped = line.strip()
        if not stripped or stripped.startswith(comment_prefix):
            continue
        match = pattern.search(line)
        if match:
            hits.append(_finding(code, "ERROR", rel, lineno, f"Forbidden token '{match.group(0)}' detected"))
    return hits


def _scan_physics_root(repo: Path, root_name: str, findings: list[dict]) -> tuple[int, int]:
    base = repo / root_name
    if not base.is_dir():
        return 0, 0
    build_files, source_files = 0, 0
    for path in sorted(base.rglob("*")):
        if not path.is_file():
            continue
        rel = path.relative_to(repo).as_posix()
        if path.name in BUILD_NAMES or path.suffix in BUILD_SUFFIXES:
            build_files += 1
            findings.extend(_scan_text_file(rel, path, FAST_MATH_RE, "PHYSICS_FORBIDDEN_FAST_MATH", True))
        elif root_name != "native" and path.suffix in PHYSICS_SOURCE_SUFFIXES:
            source_files += 1
            findings.extend(_scan_text_file(rel, path, UNORDERED_RE, "PHYSICS_UNORDERED_CONTAINER", False))
    return build_files, source_files


def scan_physics_static(repo: Path) -> dict:
    findings: list[dict] = []
    build_files, source_files = 0, 0
    for root_name in ("engine_physics_next", "zenith/physics", "native"):
        b_cnt, s_cnt = _scan_physics_root(repo, root_name, findings)
        build_files += b_cnt
        source_files += s_cnt
    return {"status": "PASS" if not findings else "FAIL", "build_files_scanned": build_files, "source_files_scanned": source_files, "findings": findings}


def audit_binary_endianness_sources(repo: Path) -> dict:
    findings: list[dict] = []
    checks = [
        ("zenith/physics/duel_packet.hpp", ("0x314c5544", "0x31524c44", "header = 32")),
        ("zenith/physics/arena_frame.hpp", ("frameBytes = 304",)),
        ("tools/zenith_physics_tests/PracticeRecordingOracle.java", ("ByteOrder.LITTLE_ENDIAN",)),
    ]
    verified = 0
    for rel, tokens in checks:
        path = repo / rel
        if not path.is_file():
            continue
        verified += 1
        text = path.read_text(encoding="utf-8", errors="replace")
        for token in tokens:
            if token not in text:
                findings.append(_finding("BINARY_ENDIANNESS_CONTRACT_MISSING", "ERROR", rel, 1, f"Missing explicit little-endian contract marker '{token}'"))
    return {"status": "PASS" if not findings else "FAIL", "files_verified": verified, "findings": findings}


def _apply_ulp_offset(value: float, ulp_offset: int) -> float:
    direction = math.inf if ulp_offset > 0 else -math.inf
    result = value
    for _ in range(abs(ulp_offset)):
        result = math.nextafter(result, direction)
    return result


def _button_for_tick(tick: int, first_mod: int, first_val: int, second_mod: int, second_val: int) -> int:
    if tick % first_mod == 0:
        return first_val
    if tick % second_mod == 0:
        return second_val
    return 0


def pack_dul1_frame(tick: int, counts: tuple[int, ...], left: tuple, right: tuple) -> bytes:
    header = DUL1_HEADER_STRUCT.pack(DUL1_MAGIC, tick, *counts)
    return header + DUL1_ACTOR_STRUCT.pack(*left) + DUL1_ACTOR_STRUCT.pack(*right)


def pack_dlr1_clip(snapshots: list[bytes], inputs: list[tuple[int, int]]) -> bytes:
    history = min(10, len(snapshots))
    count = len(inputs)
    body = b"".join(snapshots[:history]) + b"".join(DLR1_SAMPLE_STRUCT.pack(a, b, idx, idx * 16666667) for idx, (a, b) in enumerate(inputs, 1))
    total_bytes = DLR1_HEADER_BYTES + len(body)
    prefix = struct.pack("<7I", DLR1_MAGIC, total_bytes, count, count, 0, history, 0)
    checksum = binascii.crc32(prefix + body) & 0xFFFFFFFF
    return prefix + struct.pack("<I", checksum) + body


def verify_dlr1_clip(raw: bytes) -> dict:
    if len(raw) < DLR1_HEADER_BYTES:
        raise ValueError("DLR1 clip shorter than 32-byte header")
    magic, total_bytes, last, count, base, history, warm, checksum = DLR1_HEADER_STRUCT.unpack_from(raw)
    if magic != DLR1_MAGIC or total_bytes != len(raw):
        raise ValueError("Invalid DLR1 magic or length")
    computed_crc = binascii.crc32(raw[:28] + raw[32:]) & 0xFFFFFFFF
    if checksum != computed_crc:
        raise ValueError("DLR1 CRC32 mismatch")
    if struct.unpack_from("<I", raw, DLR1_HEADER_BYTES)[0] != DUL1_MAGIC:
        raise ValueError("Embedded DUL1 magic mismatch")
    return {
        "dul1_magic": hex(DUL1_MAGIC), "dul1_frame_bytes": DUL1_FRAME_BYTES,
        "dlr1_magic": hex(DLR1_MAGIC), "dlr1_header_bytes": DLR1_HEADER_BYTES,
        "dlr1_total_bytes": total_bytes, "crc32": hex(checksum),
        "ticks": count, "last": last, "base": base, "history": history, "warm": warm,
    }


def _resolve_contact(lx: float, rx: float, lz: float, rz: float, lbtn: int, rbtn: int, stats: list[int]) -> None:
    if abs(lx - rx) >= 1.15 or abs(lz - rz) >= 0.85:
        return
    stats[4] += 1
    if lbtn == 1 and rbtn != 4:
        stats[5] += 1
        stats[1] = max(0, stats[1] - 120)
        stats[2] += 1
    if rbtn == 1 and lbtn != 2:
        stats[5] += 1
        stats[0] = max(0, stats[0] - 110)
        stats[3] += 1


def simulate_duel_600(ulp_offset: int = 0) -> tuple[str, bytes]:
    lx, lz, ly, lvx, lvz, lvy = -2.0, 0.0, 0.0, 0.0, 0.0, 0.0
    rx, rz, ry, rvx, rvz, rvy = 2.0, 0.0, 0.0, 0.0, 0.0, 0.0
    stats = [10000, 10000, 0, 0, 0, 0, 0]
    snapshots: list[bytes] = []
    inputs: list[tuple[int, int]] = []
    digest = hashlib.sha256()
    for tick in range(1, DUEL_FRAMES + 1):
        ldir = 1 if (tick % 37) < 22 else -1
        rdir = -1 if (tick % 41) < 24 else 1
        lbtn = _button_for_tick(tick, 19, 1, 29, 2)
        rbtn = _button_for_tick(tick, 23, 1, 31, 4)
        lvx = (lvx + ldir * 4.5 * DUEL_DT) * 0.92
        rvx = (rvx + rdir * 4.5 * DUEL_DT) * 0.92
        lvz = (lvz + (1 if tick % 11 == 0 else -1) * 1.2 * DUEL_DT) * 0.90
        rvz = (rvz + (-1 if tick % 13 == 0 else 1) * 1.2 * DUEL_DT) * 0.90
        lx = max(-6.0, min(6.0, lx + lvx * DUEL_DT))
        rx = max(-6.0, min(6.0, rx + rvx * DUEL_DT))
        lz = max(-3.0, min(3.0, lz + lvz * DUEL_DT))
        rz = max(-3.0, min(3.0, rz + rvz * DUEL_DT))
        if abs(lx) == 6.0 or abs(rx) == 6.0:
            stats[6] += 1
        if ulp_offset != 0 and tick == 300:
            lx = _apply_ulp_offset(lx, ulp_offset)
        _resolve_contact(lx, rx, lz, rz, lbtn, rbtn, stats)
        counts = (stats[4], tick, stats[5], stats[2] + stats[3], tick // 29, 0, 0, 0, stats[6])
        left = (DUEL_OWNERS[0], lx, lz, ly, lvx, lvz, lvy, stats[0], 100, tick, 0, 0, 0, 0, 0, 0, stats[2], 0, 0, 0, 0, 0, 0, 0, lbtn)
        right = (DUEL_OWNERS[1], rx, rz, ry, rvx, rvz, rvy, stats[1], 100, tick, 0, 0, 0, 0, 0, 0, stats[3], 0, 0, 0, 0, 0, 0, 0, rbtn)
        frame_bytes = pack_dul1_frame(tick, counts, left, right)
        snapshots.append(frame_bytes)
        inputs.append((lbtn, rbtn))
        digest.update(frame_bytes)
    return digest.hexdigest(), pack_dlr1_clip(snapshots, inputs)


def _replay_worker(ulp_offset: int) -> str:
    sha, _ = simulate_duel_600(ulp_offset=ulp_offset)
    return sha


def run_replay_determinism(repeats: int = 10, workers: int = 2, ulp_offset: int = 0) -> dict:
    findings: list[dict] = []
    run_hashes: list[str] = []
    clip_bytes = b""
    for _ in range(repeats):
        sha, clip_bytes = simulate_duel_600(ulp_offset=ulp_offset)
        run_hashes.append(sha)
    clip_meta = verify_dlr1_clip(clip_bytes)
    if workers > 1:
        with ProcessPoolExecutor(max_workers=workers) as pool:
            worker_hashes = list(pool.map(_replay_worker, [ulp_offset] * workers))
    else:
        worker_hashes = [_replay_worker(ulp_offset)]
    unique_hashes = sorted(set(run_hashes + worker_hashes))
    if len(unique_hashes) != 1:
        findings.append(_finding("PHYSICS_REPLAY_NONDETERMINISTIC", "ERROR", "replay", DUEL_FRAMES, f"Replay produced {len(unique_hashes)} distinct hashes"))
    observed = run_hashes[0]
    if observed != GOLDEN_REPLAY_SHA256:
        code = "PHYSICS_REPLAY_ULP_DRIFT" if abs(ulp_offset) > 1 else "PHYSICS_REPLAY_GOLDEN_MISMATCH"
        findings.append(_finding(code, "ERROR", "replay", DUEL_FRAMES, f"600-frame replay SHA-256 {observed} != golden {GOLDEN_REPLAY_SHA256}", observed_sha256=observed, golden_sha256=GOLDEN_REPLAY_SHA256, ulp_offset=ulp_offset))
    return {
        "status": "PASS" if not findings else "FAIL", "frames": DUEL_FRAMES,
        "repeats": repeats, "workers": workers, "observed_sha256": observed,
        "golden_sha256": GOLDEN_REPLAY_SHA256, "all_runs_identical": len(unique_hashes) == 1,
        "clip_verification": clip_meta, "findings": findings,
    }


def run_gate(repo: Path, strict: bool = False, repeats: int = 10, workers: int = 2, ulp_offset: int = 0) -> dict:
    root = repo.resolve()
    physics_static = scan_physics_static(root)
    endian_sources = audit_binary_endianness_sources(root)
    replay_result = run_replay_determinism(repeats=repeats, workers=workers, ulp_offset=ulp_offset)
    linux_audit = audit_linux_config_hashes(root)
    macos_audit = audit_macos_launcher(root)
    shell_audit = audit_shell_scripts_and_gitattributes(root)
    cross_os_findings = linux_audit["findings"] + macos_audit["findings"] + shell_audit["findings"]
    core_ok = not (physics_static["findings"] + endian_sources["findings"] + replay_result["findings"])
    cross_os_ok = not cross_os_findings
    passed = core_ok and (cross_os_ok if strict else True)
    return {
        "repo": str(root), "strict": strict,
        "overall_status": "PASS" if passed else "FAIL",
        "core_status": "PASS" if core_ok else "FAIL",
        "cross_os_status": "PASS" if cross_os_ok else "FAIL",
        "physics_static_scan": physics_static, "binary_endianness_sources": endian_sources,
        "replay_determinism": replay_result, "exit_code": 0 if passed else 1,
        "cross_os_launcher_audit": {
            "linux_config_hashes": linux_audit, "macos_launcher": macos_audit,
            "shell_and_gitattributes": shell_audit, "total_findings": len(cross_os_findings),
        },
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="L199 physics replay determinism & cross-OS launcher audit gate")
    parser.add_argument("--repo", type=Path, default=Path("."), help="Repository root to audit")
    parser.add_argument("--strict", action="store_true", help="Fail non-zero on cross-OS launcher/EOL drift findings")
    parser.add_argument("--json", action="store_true", help="Emit full JSON diagnostic report")
    parser.add_argument("--repeats", type=int, default=10, help="Sequential 600-frame replay repetitions")
    parser.add_argument("--workers", type=int, default=2, help="Cross-process worker count for parity verification")
    parser.add_argument("--ulp-offset", type=int, default=0, help="Inject ULP perturbation for fault-injection testing")
    args = parser.parse_args(argv)
    report = run_gate(args.repo, strict=args.strict, repeats=args.repeats, workers=args.workers, ulp_offset=args.ulp_offset)
    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        print(
            f"[L199 Gate] overall={report['overall_status']} core={report['core_status']} "
            f"cross_os={report['cross_os_status']} replay_sha256={report['replay_determinism']['observed_sha256']} "
            f"cross_os_findings={report['cross_os_launcher_audit']['total_findings']}"
        )
    return int(report["exit_code"])


if __name__ == "__main__":
    raise SystemExit(main())
