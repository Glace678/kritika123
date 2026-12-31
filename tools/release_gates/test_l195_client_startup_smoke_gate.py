#!/usr/bin/env python3
"""
职责：验证 L195 冷启动发布门禁对主干基线失配、洁净放行以及固定配置档与 overlay.sha256 篡改注入的 100% 阻断能力。
上下游：上游导入同目录 client_startup_smoke_gate.py 并只读检查仓库主干或独立沙盒目录；下游供本地与 CI unittest 执行。
线程不变量：所有破坏性故障注入均在独立 TemporaryDirectory 沙盒内执行，绝不修改仓库真实源码、配置档或 overlay.sha256。
修改后的验证方法：运行 python3 -m unittest tools/release_gates/test_l195_client_startup_smoke_gate.py -v。
"""

from __future__ import annotations

import contextlib
import hashlib
import io
import json
from pathlib import Path
import sys
import tempfile
import unittest

_GATE_DIR = Path(__file__).resolve().parent
_REPO_ROOT = _GATE_DIR.parents[1]
if str(_GATE_DIR) not in sys.path:
    sys.path.insert(0, str(_GATE_DIR))

import client_startup_smoke_gate as gate


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _render_csharp_table(method_name: str, entries: dict[str, str]) -> str:
    rows = [f'            {{ "{rel}", "{sha}" }}' for rel, sha in sorted(entries.items())]
    joined = ",\n".join(rows)
    return (
        "public static class Stub {\n"
        f"    public static Dictionary<string, string> {method_name}()\n"
        "    {\n"
        "        return new Dictionary<string, string>(StringComparer.OrdinalIgnoreCase) {\n"
        f"{joined}\n"
        "        };\n"
        "    }\n"
        "}\n"
    )


def _write_file(path: Path, content: bytes) -> str:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(content)
    return _sha256_bytes(content)


def _build_clean_sandbox(root: Path) -> dict[str, str]:
    physx_60 = b'<?xml version="1.0" encoding="utf-8"?><PhysX fps="60"/>\n'
    balanced = b'<?xml version="1.0" encoding="utf-8"?><Profile name="balanced"/>\n'
    sys_tpl = b'<?xml version="1.0" encoding="utf-8"?><config/>\n'

    sha_physx_60 = _write_file(root / "kritika_test/profiles/p9/physx-60.xml", physx_60)
    sha_balanced = _write_file(root / "kritika_test/profiles/balanced-144hz.xml", balanced)
    sha_sys_tpl = _write_file(root / "tools/templates/systemconfig.xml", sys_tpl)

    pinned = {
        "balanced-144hz.xml": sha_balanced,
        "p9/physx-60.xml": sha_physx_60,
    }
    launcher_bytes = _render_csharp_table("BuildPinnedProfiles", pinned).encode("utf-8")
    verifier_bytes = _render_csharp_table("CreateDefaultProfileHashes", pinned).encode("utf-8")
    sha_launcher = _write_file(root / gate.LAUNCHER_REL, launcher_bytes)
    sha_verifier = _write_file(root / gate.VERIFIER_REL, verifier_bytes)

    overlay_entries = [
        (sha_balanced, "kritika_test/profiles/balanced-144hz.xml"),
        (sha_physx_60, "kritika_test/profiles/p9/physx-60.xml"),
        (sha_sys_tpl, "kritika_test/systemconfig.xml"),
        (sha_launcher, gate.LAUNCHER_REL),
        (sha_verifier, gate.VERIFIER_REL),
    ]
    overlay_text = "\n".join(f"{sha}  {rel}" for sha, rel in overlay_entries) + "\n"
    _write_file(root / gate.OVERLAY_MANIFEST_REL, overlay_text.encode("utf-8"))
    return {
        "p9/physx-60.xml": sha_physx_60,
        "balanced-144hz.xml": sha_balanced,
    }


def _run_cli_json(repo_root: Path) -> tuple[int, dict]:
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        code = gate.main(["--repo-root", str(repo_root)])
    return code, json.loads(buf.getvalue())


class TestL195ClientStartupSmokeGate(unittest.TestCase):
    def test_baseline_repo_reports_exact_6_pinned_and_13_overlay_mismatches(self) -> None:
        code, report = _run_cli_json(_REPO_ROOT)
        self.assertEqual(code, 1)
        self.assertFalse(report["ok"])

        pinned = report["checks"]["pinned_profile_hashes"]
        self.assertFalse(pinned["ok"])
        self.assertEqual(pinned["launcher_count"], 25)
        self.assertEqual(pinned["verifier_count"], 25)
        self.assertEqual(pinned["table_drift_count"], 0)
        self.assertEqual(pinned["missing_count"], 0)
        self.assertEqual(pinned["mismatch_count"], 6)
        self.assertEqual(
            [item["path"] for item in pinned["mismatches"]],
            [
                "p9/physx-120.xml",
                "p9/physx-144.xml",
                "p9/physx-240.xml",
                "p9/physx-30.xml",
                "p9/physx-45.xml",
                "p9/physx-60.xml",
            ],
        )

        overlay = report["checks"]["overlay_sha256"]
        self.assertFalse(overlay["ok"])
        self.assertEqual(overlay["entry_count"], 125)
        self.assertEqual(overlay["duplicate_count"], 0)
        self.assertEqual(overlay["missing_count"], 0)
        self.assertEqual(overlay["mismatch_count"], 13)
        self.assertEqual(
            overlay["unlisted_launcher_sources"],
            [
                "kritika_test/tools/L153_AtomicTransaction.cs",
                "kritika_test/tools/L153_ManifestVerifier.cs",
                "kritika_test/tools/L153_ProcessBoundaryGuard.cs",
            ],
        )
        self.assertEqual(len(report["refresh_manifest"]["pinned_profiles"]), 6)
        self.assertEqual(len(report["refresh_manifest"]["overlay_lines"]), 13)

    def test_clean_sandbox_passes_all_checks(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _build_clean_sandbox(root)
            code, report = _run_cli_json(root)
            self.assertEqual(code, 0)
            self.assertTrue(report["ok"])
            self.assertTrue(report["checks"]["pinned_profile_hashes"]["ok"])
            self.assertTrue(report["checks"]["overlay_sha256"]["ok"])
            self.assertEqual(report["checks"]["overlay_sha256"]["unlisted_launcher_sources"], [])

    def test_tampered_p9_physx_60_xml_triggers_pinned_hash_block(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            hashes = _build_clean_sandbox(root)
            tampered_bytes = b'<?xml version="1.0" encoding="utf-8"?><PhysX fps="999"/>\n'
            tampered_path = root / "kritika_test/profiles/p9/physx-60.xml"
            tampered_path.write_bytes(tampered_bytes)

            code, report = _run_cli_json(root)
            self.assertEqual(code, 1)
            self.assertFalse(report["ok"])

            pinned = report["checks"]["pinned_profile_hashes"]
            self.assertFalse(pinned["ok"])
            self.assertEqual(pinned["mismatch_count"], 1)
            mismatch = pinned["mismatches"][0]
            self.assertEqual(mismatch["path"], "p9/physx-60.xml")
            self.assertEqual(mismatch["expected_sha256"], hashes["p9/physx-60.xml"])
            self.assertEqual(mismatch["actual_sha256"], _sha256_bytes(tampered_bytes))

    def test_tampered_overlay_sha256_entry_is_blocked(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _build_clean_sandbox(root)
            manifest = root / gate.OVERLAY_MANIFEST_REL
            lines = manifest.read_text(encoding="utf-8").splitlines()
            fake_sha = "0" * 64
            lines[0] = f"{fake_sha}  kritika_test/profiles/balanced-144hz.xml"
            manifest.write_text("\n".join(lines) + "\n", encoding="utf-8")

            code, report = _run_cli_json(root)
            self.assertEqual(code, 1)
            self.assertFalse(report["ok"])
            self.assertTrue(report["checks"]["pinned_profile_hashes"]["ok"])

            overlay = report["checks"]["overlay_sha256"]
            self.assertFalse(overlay["ok"])
            self.assertEqual(overlay["mismatch_count"], 1)
            mismatch = overlay["mismatches"][0]
            self.assertEqual(mismatch["path"], "kritika_test/profiles/balanced-144hz.xml")
            self.assertEqual(mismatch["expected_sha256"], fake_sha)
            self.assertNotEqual(mismatch["actual_sha256"], fake_sha)

    def test_source_table_drift_between_launcher_and_verifier_is_blocked(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            hashes = _build_clean_sandbox(root)
            drifted = dict(hashes)
            drifted["p9/physx-60.xml"] = "f" * 64
            verifier_bytes = _render_csharp_table("CreateDefaultProfileHashes", drifted).encode("utf-8")
            _write_file(root / gate.VERIFIER_REL, verifier_bytes)

            result = gate.check_pinned_profile_hashes(root)
            self.assertFalse(result["ok"])
            self.assertEqual(result["table_drift_count"], 1)
            self.assertEqual(result["table_drift"][0]["path"], "p9/physx-60.xml")

    def test_overlay_duplicate_missing_and_unlisted_launcher_source_reported(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _build_clean_sandbox(root)
            manifest = root / gate.OVERLAY_MANIFEST_REL
            existing = manifest.read_text(encoding="utf-8").splitlines()
            existing.append(existing[0])
            existing.append(f'{"a" * 64}  kritika_test/profiles/missing.xml')
            manifest.write_text("\n".join(existing) + "\n", encoding="utf-8")
            _write_file(root / "kritika_test/tools/NewGuard.cs", b"class NewGuard {}\n")

            result = gate.check_overlay_sha256(root)
            self.assertFalse(result["ok"])
            self.assertEqual(result["duplicate_count"], 1)
            self.assertEqual(result["missing_count"], 1)
            self.assertEqual(result["unlisted_launcher_sources"], ["kritika_test/tools/NewGuard.cs"])


if __name__ == "__main__":
    unittest.main()
