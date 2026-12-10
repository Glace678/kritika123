#!/usr/bin/env python3
"""S10 Master Client Overlay Gate for kritika123 (Stage 1 Baseline & Stage 2 Full Audit).

Executes 5 comprehensive client/overlay verification gates:
  Gate 1: PowerShell 5.1 strict compliance (UTF-8 BOM \\xEF\\xBB\\xBF + \\r\\n CRLF +
          lexical/regex zero-PS7 operator scan: ??, ?., &&, ||, ternary) & .cmd CRLF check.
  Gate 2: C# 5.0 (/langversion:5) strict static lexer & syntax scanner (strips comments &
          string literals while intercepting $"...", ?., ??=, nameof(, => expression-bodied
          members, out var / call-site inline out declarations, auto-property initializers,
          using static, when-filters, and bracket imbalance).
  Gate 3: Real /usr/bin/lua5.1 syntax compilation + runtime execution tests across all
          repository .lua formula, state, and AI scripts.
  Gate 4: XML (XXE-safe) & JSON (duplicate-key-safe) well-formedness + overlay.sha256
          manifest audit + isolated idempotent overlay apply/rollback & tamper-rejection test.
  Gate 5: Ironclad >10 MiB / forbidden binary (.exe/.dll/.db/.rar/.zst/.alp/.alph/.bik/
          .fsb/.jar/.class) / hardcoded secret / fabricated performance claim redline scan.
"""
from __future__ import annotations

import argparse
import base64
import datetime
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import time
import uuid
import xml.etree.ElementTree as ET

TOOLS_DIR = Path(__file__).resolve().parent
REPO_ROOT = TOOLS_DIR.parent


def _discover_binary(env_keys: tuple[str, ...], names: tuple[str, ...], fallback: Path) -> Path:
    for ek in env_keys:
        val = os.environ.get(ek)
        if val and Path(val).is_file():
            return Path(val)
    for name in names:
        found = shutil.which(name)
        if found:
            return Path(found)
    return fallback


def _discover_resource_root() -> Path:
    env_res = os.environ.get("KRITIKA_RESOURCE_ROOT")
    if env_res and Path(env_res).is_dir():
        return Path(env_res)
    here = Path(__file__).resolve()
    for ancestor in [here.parents[1], *here.parents[2:6]]:
        for rel in ("Resource", "runtime/Resource"):
            cand = ancestor / rel
            try:
                if (cand / "Common/Script/AIScripts/Constants.lua").is_file():
                    return cand
            except OSError:
                continue
    for fb in (Path(r"E:\疾风之刃\Resource"), Path("/var/tmp/kritika_work/runtime/Resource")):
        try:
            if fb.is_dir():
                return fb
        except OSError:
            continue
    return Path("/var/tmp/kritika_work/runtime/Resource")


DEFAULT_LUA51 = _discover_binary(("LUA51_BIN",), ("lua5.1", "lua51"), Path("/usr/bin/lua5.1"))
DEFAULT_LUAC51 = _discover_binary(("LUAC51_BIN",), ("luac5.1", "luac51"), Path("/usr/bin/luac5.1"))
DEFAULT_RESOURCE_ROOT = _discover_resource_root()
DEFAULT_TEMP_ROOT = Path(tempfile.gettempdir()) / "kritika123_p5_s10_gate"
WINDOWS_CSC5_PATH = Path(r"C:\Windows\Microsoft.NET\Framework\v4.0.30319\csc.exe")

UTF8_BOM = b"\xef\xbb\xbf"
MAX_WORKTREE_FILE_BYTES = 10 * 1024 * 1024  # 10 MiB strict redline

FORBIDDEN_EXTENSIONS = {
    ".exe",
    ".dll",
    ".db",
    ".sqlite",
    ".sqlite3",
    ".rar",
    ".zst",
    ".alp",
    ".alph",
    ".bik",
    ".fsb",
    ".jar",
    ".class",
}

SECRET_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    ("aws_access_key", re.compile(r"\bAKIA[0-9A-Z]{16}\b")),
    ("github_pat_classic", re.compile(r"\bghp_[A-Za-z0-9]{36}\b")),
    ("github_pat_fine", re.compile(r"\bgithub_pat_[A-Za-z0-9_]{50,}\b")),
    ("openai_or_api_secret", re.compile(r"\bsk-(?:proj-)?[A-Za-z0-9]{32,}\b")),
    ("google_api_key", re.compile(r"\bAIza[0-9A-Za-z\-_]{35}\b")),
    ("slack_token", re.compile(r"\bxox[baprs]-[0-9A-Za-z\-]{20,}\b")),
    (
        "pem_private_key",
        re.compile(r"-----BEGIN (?:RSA |EC |OPENSSH |DSA )?PRIVATE KEY-----"),
    ),
]

FAKE_PERF_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    (
        "false_windows_visual_verified",
        re.compile(r"windows_visual_verified\s*[\"']?\s*[:=]\s*true\b", re.IGNORECASE),
    ),
    (
        "false_windows_gpu_claim",
        re.compile(r"已在\s*Windows\s*(?:10|11|真机|物理机)[^。\n]{0,20}实测通过"),
    ),
    (
        "exaggerated_fps_multiplier",
        re.compile(r"(?:FPS|帧率)\s*(?:提升|暴涨)\s*[2-9][0-9]{2}\s*%", re.IGNORECASE),
    ),
]

SCANNER_SELF_FILES = {
    "tools/p5_master_overlay_gate.py",
    "docs/P5_CROSS_AUDIT_REPORT.md",
    "docs/P5_MASTER_QA_REPORT.md",
}

CS_NON_RETURN_KEYWORDS = {
    "return",
    "throw",
    "new",
    "if",
    "while",
    "for",
    "foreach",
    "switch",
    "using",
    "lock",
    "catch",
    "when",
    "case",
    "await",
    "typeof",
    "sizeof",
    "checked",
    "unchecked",
    "default",
    "nameof",
}


def cleanup_path_tree(target: Path) -> None:
    """Recursively clean up temporary files/directories via pure pathlib."""
    if not target.exists() and not target.is_symlink():
        return
    if target.is_file() or target.is_symlink():
        target.unlink(missing_ok=True)
        return
    for entry in sorted(target.rglob("*"), key=lambda p: len(p.parts), reverse=True):
        if entry.is_file() or entry.is_symlink():
            entry.unlink(missing_ok=True)
        elif entry.is_dir():
            try:
                entry.rmdir()
            except OSError:
                pass
    try:
        target.rmdir()
    except OSError:
        pass


def git_pending_and_tracked(repo: Path) -> tuple[set[str], set[str]]:
    pending: set[str] = set()
    st_lines = subprocess.check_output(
        ["git", "-C", str(repo), "status", "--porcelain", "-uall"],
        text=True,
    ).splitlines()
    for line in st_lines:
        if len(line) < 4:
            continue
        p = line[3:].strip()
        if " -> " in p:
            p = p.split(" -> ", 1)[1].strip()
        pending.add(p.strip('"'))
    tracked = set(
        subprocess.check_output(
            ["git", "-C", str(repo), "ls-files"],
            text=True,
        ).splitlines()
    )
    return pending, tracked


# ---- Gate 1: PowerShell 5.1 & .cmd Compliance ----


def strip_powershell_comments_and_strings(text: str) -> str:
    """Lexically strip PS comments, here-strings, single-quoted and double-quoted strings."""
    out: list[str] = []
    n = len(text)
    i = 0
    while i < n:
        ch = text[i]
        nxt = text[i + 1] if i + 1 < n else ""

        if ch == "<" and nxt == "#":
            i += 2
            while i + 1 < n and not (text[i] == "#" and text[i + 1] == ">"):
                if text[i] == "\n":
                    out.append("\n")
                i += 1
            i += 2
            continue

        if ch == "#":
            while i < n and text[i] != "\n":
                i += 1
            continue

        if ch == "@" and nxt in ('"', "'"):
            quote = nxt
            j = i + 2
            while j < n and text[j] in (" ", "\t", "\r"):
                j += 1
            if j < n and text[j] == "\n":
                out.append('""\n')
                i = j + 1
                end_marker = quote + "@"
                while i < n:
                    line_start = i
                    while i < n and text[i] != "\n":
                        i += 1
                    line_content = text[line_start:i].rstrip("\r")
                    if i < n and text[i] == "\n":
                        out.append("\n")
                        i += 1
                    if line_content == end_marker:
                        break
                continue

        if ch == "'":
            out.append("''")
            i += 1
            while i < n:
                if text[i] == "'":
                    if i + 1 < n and text[i + 1] == "'":
                        i += 2
                        continue
                    i += 1
                    break
                if text[i] == "\n":
                    out.append("\n")
                i += 1
            continue

        if ch == '"':
            out.append('""')
            i += 1
            while i < n:
                if text[i] == "`" and i + 1 < n:
                    if text[i + 1] == "\n":
                        out.append("\n")
                    i += 2
                    continue
                if text[i] == '"':
                    if i + 1 < n and text[i + 1] == '"':
                        i += 2
                        continue
                    i += 1
                    break
                if text[i] == "\n":
                    out.append("\n")
                i += 1
            continue

        out.append(ch)
        i += 1
    return "".join(out)


PS7_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    ("null_coalescing_assign_ps7", re.compile(r"\?\?=")),
    ("null_coalescing_ps7", re.compile(r"\?\?")),
    ("null_conditional_member_ps7", re.compile(r"(?<!\$)\?\.[A-Za-z_]")),
    ("null_conditional_index_ps7", re.compile(r"(?<!\$)\?\[")),
    ("pipeline_chain_and_ps7", re.compile(r"&&")),
    ("pipeline_chain_or_ps7", re.compile(r"\|\|")),
    (
        "ternary_operator_ps7",
        re.compile(
            r"(?:\$[A-Za-z_][A-Za-z0-9_]*|[\)\]\w])\s+\?(?![\?\.\[=])\s+[^|;\r\n{}]+\s+:\s+[^|;\r\n{}]+"
        ),
    ),
]


def gate_1_ps51_and_cmd_scan(pending: set[str]) -> dict[str, object]:
    t0 = time.perf_counter()
    ps1_files = sorted(REPO_ROOT.rglob("*.ps1"))
    cmd_files = sorted(list(REPO_ROOT.rglob("*.cmd")) + list(REPO_ROOT.rglob("*.bat")))

    ps1_violations: list[dict[str, object]] = []
    cmd_violations: list[dict[str, object]] = []

    for p in ps1_files:
        rel = p.relative_to(REPO_ROOT).as_posix()
        raw = p.read_bytes()
        issues: list[str] = []

        if not raw.startswith(UTF8_BOM):
            issues.append("missing_utf8_bom_EF_BB_BF")

        body_bytes = raw[3:] if raw.startswith(UTF8_BOM) else raw
        try:
            decoded = body_bytes.decode("utf-8")
        except UnicodeDecodeError as exc:
            issues.append(f"invalid_utf8:{exc}")
            decoded = body_bytes.decode("utf-8", errors="replace")

        bare_lf = len(re.findall(rb"(?<!\r)\n", body_bytes))
        bare_cr = len(re.findall(rb"\r(?!\n)", body_bytes))
        crlf_count = body_bytes.count(b"\r\n")
        if bare_lf > 0 or bare_cr > 0 or (len(body_bytes) > 0 and crlf_count == 0 and b"\n" in body_bytes):
            issues.append(f"non_crlf_line_endings(bare_lf={bare_lf},bare_cr={bare_cr})")

        stripped = strip_powershell_comments_and_strings(decoded)
        for line_no, code_line in enumerate(stripped.splitlines(), 1):
            for rule_name, pat in PS7_PATTERNS:
                m = pat.search(code_line)
                if m:
                    issues.append(f"L{line_no}:{rule_name}({m.group(0).strip()[:32]})")

        if issues:
            ps1_violations.append(
                {
                    "file": rel,
                    "is_pending_or_modified": rel in pending,
                    "issues": issues,
                }
            )

    for p in cmd_files:
        rel = p.relative_to(REPO_ROOT).as_posix()
        raw = p.read_bytes()
        issues = []
        if raw.startswith(UTF8_BOM):
            issues.append("unexpected_utf8_bom_in_cmd_batch")
        if any(b >= 0x80 for b in raw):
            issues.append("non_ascii_byte_in_cmd_batch")
        bare_lf = len(re.findall(rb"(?<!\r)\n", raw))
        bare_cr = len(re.findall(rb"\r(?!\n)", raw))
        if bare_lf > 0 or bare_cr > 0:
            issues.append(f"non_crlf_line_endings(bare_lf={bare_lf},bare_cr={bare_cr})")
        if issues:
            cmd_violations.append(
                {
                    "file": rel,
                    "is_pending_or_modified": rel in pending,
                    "issues": issues,
                }
            )

    windows_ps51_ast_result: dict[str, object] = {"executed": False, "status": "SKIPPED_NON_WINDOWS"}
    if os.name == "nt":
        win_ps = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32/WindowsPowerShell/v1.0/powershell.exe"
        if win_ps.is_file():
            ast_script = (
                "$ErrorActionPreference='Stop';"
                "$errs=@();"
                "foreach($f in Get-ChildItem -LiteralPath . -Filter '*.ps1' -Recurse -File){"
                "$t=$null;$p=$null;"
                "$ast=[Management.Automation.Language.Parser]::ParseFile($f.FullName,[ref]$t,[ref]$p);"
                "if($p.Count -gt 0){foreach($e in $p){$errs+=($f.Name+':'+$e.Message)}};"
                "$mod=@($t|Where-Object{@('QuestionQuestion','QuestionQuestionEquals','QuestionDot','QuestionLBracket','AndAnd','OrOr') -contains $_.Kind.ToString()});"
                "if($mod.Count -gt 0){$errs+=($f.Name+':PS7Token')};"
                "$tern=$ast.Find({param($n) $n.GetType().Name -eq 'TernaryExpressionAst'},$true);"
                "if($null -ne $tern){$errs+=($f.Name+':TernaryAst')}"
                "};"
                "if($errs.Count -gt 0){$errs -join '; ' | Write-Error; exit 2};"
                "Write-Output 'PS51_AST_OK'; exit 0"
            )
            encoded_cmd = base64.b64encode(ast_script.encode("utf-16-le")).decode("ascii")
            r_ast = subprocess.run(
                [str(win_ps), "-NoProfile", "-NonInteractive", "-EncodedCommand", encoded_cmd],
                cwd=str(REPO_ROOT),
                capture_output=True,
                text=True,
                timeout=60,
            )
            ast_ok = r_ast.returncode == 0 and "PS51_AST_OK" in r_ast.stdout
            windows_ps51_ast_result = {
                "executed": True,
                "status": "PASS" if ast_ok else "FAIL",
                "powershell_exe": str(win_ps),
                "output": (r_ast.stdout + r_ast.stderr).strip()[:400],
            }
            if not ast_ok:
                ps1_violations.append(
                    {
                        "file": "<windows_ps51_ast_parser>",
                        "is_pending_or_modified": True,
                        "issues": [windows_ps51_ast_result["output"] or "native_ps51_ast_failed"],
                    }
                )

    ok = not ps1_violations and not cmd_violations
    return {
        "status": "PASS" if ok else "FAIL",
        "ps1_scanned": len(ps1_files),
        "ps1_pending_or_modified_scanned": sum(
            1 for p in ps1_files if p.relative_to(REPO_ROOT).as_posix() in pending
        ),
        "cmd_scanned": len(cmd_files),
        "windows_ps51_ast": windows_ps51_ast_result,
        "ps1_violations": ps1_violations,
        "cmd_violations": cmd_violations,
        "elapsed_ms": round((time.perf_counter() - t0) * 1000.0, 1),
    }


# ---- Gate 2: C# 5.0 (/langversion:5) Strict Static Syntax Scanner ----


def _is_method_or_delegate_signature_header(header: str) -> bool:
    """Return True if header preceding '(' is a C# method/delegate declaration rather than a call site."""
    cleaned = re.sub(r"\[[^\]]*\]", " ", header).strip()
    if not cleaned or "=" in cleaned:
        return False
    m = re.search(
        r"\b([A-Za-z_][A-Za-z0-9_<>.\[\]?]*)\s+([A-Za-z_][A-Za-z0-9_]*)\s*$",
        cleaned,
    )
    if not m:
        return False
    ret_token = m.group(1).split("<", 1)[0].rstrip("?[]")
    return ret_token not in CS_NON_RETURN_KEYWORDS


def scan_csharp5_file(source: str) -> list[str]:
    """Lexically strip comments/strings and detect C# 6.0+ constructs & bracket mismatches."""
    issues: list[str] = []
    stripped_chars: list[str] = []
    bracket_stack: list[tuple[str, int, int]] = []
    matching_open = {")": "(", "]": "[", "}": "{"}

    n = len(source)
    i = 0
    line = 1
    col = 1

    def _advance(steps: int = 1) -> None:
        nonlocal i, line, col
        for _ in range(steps):
            if i < n:
                if source[i] == "\n":
                    line += 1
                    col = 1
                else:
                    col += 1
                i += 1

    while i < n:
        ch = source[i]
        nxt = source[i + 1] if i + 1 < n else ""
        nxt2 = source[i + 2] if i + 2 < n else ""

        if ch == "#" and (i == 0 or source[i - 1] in ("\n", "\r", " ", "\t")):
            while i < n and source[i] != "\n":
                _advance()
            continue

        if ch == "/" and nxt == "/":
            while i < n and source[i] != "\n":
                _advance()
            continue

        if ch == "/" and nxt == "*":
            start_line, start_col = line, col
            _advance(2)
            closed = False
            while i + 1 < n:
                if source[i] == "*" and source[i + 1] == "/":
                    _advance(2)
                    closed = True
                    break
                if source[i] == "\n":
                    stripped_chars.append("\n")
                _advance()
            if not closed:
                issues.append(f"L{start_line}:C{start_col}:unclosed_block_comment")
            continue

        if (ch == "$" and nxt == '"') or (
            (ch == "$" and nxt == "@" and nxt2 == '"')
            or (ch == "@" and nxt == "$" and nxt2 == '"')
        ):
            issues.append(f"L{line}:C{col}:csharp6_interpolated_string")
            is_verbatim = "@" in (ch, nxt)
            _advance(3 if is_verbatim else 2)
            stripped_chars.append('""')
            while i < n:
                if is_verbatim:
                    if source[i] == '"':
                        if i + 1 < n and source[i + 1] == '"':
                            _advance(2)
                            continue
                        _advance()
                        break
                    if source[i] == "\n":
                        stripped_chars.append("\n")
                    _advance()
                else:
                    if source[i] == "\\" and i + 1 < n:
                        _advance(2)
                        continue
                    if source[i] == '"':
                        _advance()
                        break
                    if source[i] == "\n":
                        stripped_chars.append("\n")
                    _advance()
            continue

        if ch == "@" and nxt == '"':
            start_line, start_col = line, col
            _advance(2)
            stripped_chars.append('""')
            closed = False
            while i < n:
                if source[i] == '"':
                    if i + 1 < n and source[i + 1] == '"':
                        _advance(2)
                        continue
                    _advance()
                    closed = True
                    break
                if source[i] == "\n":
                    stripped_chars.append("\n")
                _advance()
            if not closed:
                issues.append(f"L{start_line}:C{start_col}:unclosed_verbatim_string")
            continue

        if ch == '"':
            start_line, start_col = line, col
            _advance()
            stripped_chars.append('""')
            closed = False
            while i < n:
                if source[i] == "\\" and i + 1 < n:
                    _advance(2)
                    continue
                if source[i] == '"':
                    _advance()
                    closed = True
                    break
                if source[i] == "\n":
                    issues.append(f"L{start_line}:C{start_col}:unclosed_string_literal")
                    stripped_chars.append("\n")
                    closed = True
                    break
                _advance()
            if not closed:
                issues.append(f"L{start_line}:C{start_col}:unclosed_string_literal")
            continue

        if ch == "'":
            start_line, start_col = line, col
            _advance()
            stripped_chars.append("'a'")
            closed = False
            while i < n:
                if source[i] == "\\" and i + 1 < n:
                    _advance(2)
                    continue
                if source[i] == "'":
                    _advance()
                    closed = True
                    break
                if source[i] == "\n":
                    break
                _advance()
            if not closed:
                issues.append(f"L{start_line}:C{start_col}:unclosed_char_literal")
            continue

        if ch in ("(", "[", "{"):
            bracket_stack.append((ch, line, col))
        elif ch in (")", "]", "}"):
            if not bracket_stack or bracket_stack[-1][0] != matching_open[ch]:
                issues.append(f"L{line}:C{col}:unmatched_closing_bracket('{ch}')")
            else:
                bracket_stack.pop()

        stripped_chars.append(ch)
        _advance()

    for open_br, b_line, b_col in bracket_stack:
        issues.append(f"L{b_line}:C{b_col}:unclosed_opening_bracket('{open_br}')")

    stripped = "".join(stripped_chars)
    stripped_lines = stripped.splitlines()

    cs6_line_patterns: list[tuple[str, re.Pattern[str]]] = [
        ("csharp6_null_conditional_member", re.compile(r"\?\s*\.[A-Za-z_]")),
        ("csharp6_null_conditional_index", re.compile(r"\?\[\s*[^\s\]]")),
        ("csharp8_null_coalescing_assign", re.compile(r"\?\?=")),
        ("csharp6_nameof_operator", re.compile(r"\bnameof\s*\(")),
        ("csharp7_out_var_declaration", re.compile(r"\bout\s+var\b")),
        ("csharp6_using_static", re.compile(r"\busing\s+static\s+[A-Za-z_]")),
        ("csharp6_exception_filter_when", re.compile(r"\bcatch\b[^{;]*\bwhen\s*\(")),
    ]

    for ln, s_line in enumerate(stripped_lines, 1):
        for rule_name, pat in cs6_line_patterns:
            m = pat.search(s_line)
            if m:
                issues.append(f"L{ln}:{rule_name}({m.group(0).strip()[:40]})")

    auto_prop_re = re.compile(
        r"\{\s*(?:(?:public|private|protected|internal)\s+)?get\s*;"
        r"(?:\s*(?:public|private|protected|internal)\s+)?(?:\s*set\s*;)?\s*\}\s*="
    )
    for m in auto_prop_re.finditer(stripped):
        ln = stripped.count("\n", 0, m.start()) + 1
        issues.append(f"L{ln}:csharp6_auto_property_initializer")

    # Structural scan for:
    #  1) Expression-bodied members (=> at paren_depth == 0 without '=' or 'return')
    #  2) Call-site inline out <Type> <ident> (C# 7.0) inside non-declaration '(...)'
    paren_stack_is_decl: list[bool] = []
    stmt_buf: list[str] = []
    paren_arg_bufs: list[tuple[int, list[str], bool]] = []
    cur_line = 1
    k = 0
    sn = len(stripped)
    out_typed_re = re.compile(
        r"\bout\s+(?!var\b)([A-Za-z_][A-Za-z0-9_<>.\[\]]*)\s+([A-Za-z_][A-Za-z0-9_]*)\b"
    )

    while k < sn:
        c = stripped[k]
        if c == "\n":
            cur_line += 1
            stmt_buf.append(" ")
            if paren_arg_bufs:
                paren_arg_bufs[-1][1].append("\n")
            k += 1
            continue
        if c == "(":
            if not paren_stack_is_decl:
                is_decl = _is_method_or_delegate_signature_header("".join(stmt_buf))
            else:
                is_decl = False
            paren_stack_is_decl.append(is_decl)
            paren_arg_bufs.append((cur_line, [], is_decl))
            stmt_buf.append(c)
            k += 1
            continue
        if c == ")":
            if paren_stack_is_decl:
                paren_stack_is_decl.pop()
            if paren_arg_bufs:
                p_start_line, p_chars, p_is_decl = paren_arg_bufs.pop()
                if not p_is_decl:
                    arg_text = "".join(p_chars)
                    for om in out_typed_re.finditer(arg_text):
                        o_line = p_start_line + arg_text.count("\n", 0, om.start())
                        issues.append(
                            f"L{o_line}:csharp7_out_inline_declaration({om.group(0).strip()[:40]})"
                        )
            stmt_buf.append(c)
            k += 1
            continue
        if c == "=" and k + 1 < sn and stripped[k + 1] == ">":
            if not paren_stack_is_decl:
                header = "".join(stmt_buf).strip()
                has_assign = bool(re.search(r"(?<![=!<>])=(?![=>])", header))
                has_return = bool(re.search(r"\breturn\b", header))
                if not has_assign and not has_return:
                    issues.append(
                        f"L{cur_line}:csharp6_expression_bodied_member({header[-48:].strip()} =>)"
                    )
            stmt_buf.append("=>")
            if paren_arg_bufs:
                paren_arg_bufs[-1][1].append("=>")
            k += 2
            continue
        if c in (";", "{", "}") and not paren_stack_is_decl:
            stmt_buf.clear()
            k += 1
            continue
        stmt_buf.append(c)
        if paren_arg_bufs:
            paren_arg_bufs[-1][1].append(c)
        k += 1

    return issues


def gate_2_csharp5_scan(temp_dir: Path) -> dict[str, object]:
    t0 = time.perf_counter()
    cs_files = sorted(REPO_ROOT.rglob("*.cs"))
    violations: list[dict[str, object]] = []
    for p in cs_files:
        rel = p.relative_to(REPO_ROOT).as_posix()
        txt = p.read_text(encoding="utf-8-sig", errors="replace")
        file_issues = scan_csharp5_file(txt)
        if file_issues:
            violations.append(
                {
                    "file": rel,
                    "lines": len(txt.splitlines()),
                    "issues": file_issues,
                }
            )

    csc5_compile: dict[str, object] = {"executed": False, "status": "SKIPPED_NON_WINDOWS"}
    if os.name == "nt" and WINDOWS_CSC5_PATH.is_file():
        launcher_cs = REPO_ROOT / "kritika_test/tools/KritikaLauncher.cs"
        if launcher_cs.is_file():
            out_exe = temp_dir / "KritikaLauncher_s10_gate.exe"
            cmd = [
                str(WINDOWS_CSC5_PATH),
                "/nologo",
                "/langversion:5",
                "/platform:x86",
                "/target:winexe",
                "/optimize+",
                "/codepage:65001",
                "/r:System.Core.dll",
                "/r:System.Windows.Forms.dll",
                "/r:System.Drawing.dll",
                "/r:System.Xml.dll",
                f"/out:{out_exe}",
                str(launcher_cs),
            ]
            r_csc = subprocess.run(cmd, capture_output=True, text=True, timeout=60)
            compiled_ok = r_csc.returncode == 0 and out_exe.is_file()
            out_exe.unlink(missing_ok=True)
            csc5_compile = {
                "executed": True,
                "status": "PASS" if compiled_ok else "FAIL",
                "compiler": str(WINDOWS_CSC5_PATH),
                "target": launcher_cs.relative_to(REPO_ROOT).as_posix(),
                "returncode": r_csc.returncode,
                "output": (r_csc.stdout + r_csc.stderr).strip()[:600],
            }
            if not compiled_ok:
                violations.append(
                    {
                        "file": launcher_cs.relative_to(REPO_ROOT).as_posix(),
                        "lines": len(launcher_cs.read_text(encoding="utf-8-sig", errors="replace").splitlines()),
                        "issues": [f"csc_langversion5_compile_failed:{csc5_compile['output']}"],
                    }
                )
    elif os.name == "nt":
        csc5_compile = {"executed": False, "status": "SKIPPED_CSC_NOT_FOUND"}

    return {
        "status": "PASS" if not violations else "FAIL",
        "cs_files_scanned": len(cs_files),
        "files": [
            {
                "file": p.relative_to(REPO_ROOT).as_posix(),
                "lines": len(p.read_text(encoding="utf-8-sig", errors="replace").splitlines()),
            }
            for p in cs_files
        ],
        "windows_csc5_compile": csc5_compile,
        "violations": violations,
        "elapsed_ms": round((time.perf_counter() - t0) * 1000.0, 1),
    }


# ---- Gate 3: Lua 5.1 Real Syntax & Runtime Execution ----


LUA_FORMULA_SMOKE = r"""
local price_table_path = arg[1]
local enhance_path = arg[2]
local get_price_path = arg[3]
local disasm_fee_path = arg[4]

if price_table_path ~= "" then
    dofile(price_table_path)
else
    CommonItemPrice = {}
    EquipmentPrice = {}
    for i = 1, 150 do
        CommonItemPrice[i] = i * 10
        EquipmentPrice[i] = i * 50
    end
    ItemPriceRateByGrade = {LOW=1, MIDDLE=1.2, HIGH=1.5, RARE=2.0, LEGENDARY=3.5, MYTH=4.5, HEAVEN=6.0}
end

dofile(enhance_path)
dofile(get_price_path)
dofile(disasm_fee_path)

local item = {
    GetLevel = function(self) return 70 end,
    GetEnhanceLevel = function(self) return 10 end,
}
assert(GetEnhanceFee(item) == 10 + 2*70 + 5*100, "GetEnhanceFee mismatch")
assert(GetLightEnhanceFee(item) == 650, "GetLightEnhanceFee mismatch")
assert(SoloEnhanceChanceBasisPoints(15, 7) == 10000, "SoloEnhanceChanceBasisPoints pity guarantee mismatch")
assert(GetSellPrice(60, "LEGENDARY", "WEAPON") == 60 * 5 * 2, "GetSellPrice mismatch")
local fee = GetDisassembleFee("TestSword_70", 70, "LEGENDARY")
assert(type(fee) == "number" and fee >= 1, "GetDisassembleFee invalid return")
print("lua51_formula_exec_ok")
"""

SYNTHETIC_FREEZE_BIND_PREFIX = r"""
function HitFreezeForProjectile_OnBind(actor, state, stage)
    local dep = state:GetString("SpeedDependency")
    state:SetFloat("InitSpeed", actor:GetFloat(dep))
    if state:HasParam("ChangeSpeedValue") and dep ~= "Speed" then
        state:SetFloat("InitSpeed2", actor:GetFloat("Speed"))
    end
    state:SetFloat("PassedTime", 0)
    state:SetString("Flag", "false")
end

function HitFreezeForProjectile_OnUnbind(actor, state, stage)
    local dep = state:GetString("SpeedDependency")
    if state:GetString("Flag") == "true" then
        actor:SetFloat(dep, state:GetFloat("InitSpeed"))
        if state:HasParam("ChangeSpeedValue") and dep ~= "Speed" then
            actor:SetFloat("Speed", state:GetFloat("InitSpeed2"))
        end
        state:SetString("Flag", "false")
    end
end
"""


def _strip_lua_comments_and_strings(source: str) -> str:
    """Strip Lua 5.1 comments (-- and --[[...]]) and string literals ('...', "...", [[...]])."""
    out: list[str] = []
    n = len(source)
    i = 0

    def _match_long_bracket(pos: int) -> int:
        if pos >= n or source[pos] != "[":
            return -1
        j = pos + 1
        while j < n and source[j] == "=":
            j += 1
        if j < n and source[j] == "[":
            return j - pos - 1
        return -1

    while i < n:
        ch = source[i]
        nxt = source[i + 1] if i + 1 < n else ""
        if ch == "-" and nxt == "-":
            eqs = _match_long_bracket(i + 2)
            if eqs >= 0:
                close = "]" + ("=" * eqs) + "]"
                end = source.find(close, i + 4 + eqs)
                if end == -1:
                    out.append("\n" * source.count("\n", i))
                    break
                out.append("\n" * source.count("\n", i, end + len(close)))
                i = end + len(close)
                continue
            while i < n and source[i] != "\n":
                i += 1
            continue
        if ch == "[":
            eqs = _match_long_bracket(i)
            if eqs >= 0:
                close = "]" + ("=" * eqs) + "]"
                end = source.find(close, i + 2 + eqs)
                out.append('""')
                if end == -1:
                    out.append("\n" * source.count("\n", i))
                    break
                out.append("\n" * source.count("\n", i, end + len(close)))
                i = end + len(close)
                continue
        if ch in ("'", '"'):
            quote = ch
            out.append('""')
            i += 1
            while i < n:
                if source[i] == "\\" and i + 1 < n:
                    if source[i + 1] == "\n":
                        out.append("\n")
                    i += 2
                    continue
                if source[i] == quote:
                    i += 1
                    break
                if source[i] == "\n":
                    out.append("\n")
                i += 1
            continue
        out.append(ch)
        i += 1
    return "".join(out)


LUA51_FORBIDDEN_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    ("lua52_goto_keyword", re.compile(r"\bgoto\s+[A-Za-z_][A-Za-z0-9_]*\b")),
    ("lua52_label_syntax", re.compile(r"::[A-Za-z_][A-Za-z0-9_]*::")),
    ("lua53_floor_div_operator", re.compile(r"//")),
    ("lua53_bitwise_and_or", re.compile(r"[&|]")),
    ("lua52_table_unpack", re.compile(r"\btable\.unpack\b")),
]


def scan_lua51_static(lua_files: list[Path]) -> list[dict[str, str]]:
    """Static Lua 5.1 compliance & bracket-balance check that works without a Lua 5.1 binary."""
    errors: list[dict[str, str]] = []
    matching_open = {")": "(", "]": "[", "}": "{"}
    for lf in lua_files:
        rel = lf.relative_to(REPO_ROOT).as_posix()
        txt = lf.read_text(encoding="utf-8-sig", errors="replace")
        stripped = _strip_lua_comments_and_strings(txt)
        for ln_no, line in enumerate(stripped.splitlines(), 1):
            for rule_name, pat in LUA51_FORBIDDEN_PATTERNS:
                m = pat.search(line)
                if m:
                    errors.append({"file": rel, "error": f"L{ln_no}:{rule_name}({m.group(0)})"})
        stack: list[tuple[str, int]] = []
        ln = 1
        for ch in stripped:
            if ch == "\n":
                ln += 1
            elif ch in ("(", "[", "{"):
                stack.append((ch, ln))
            elif ch in (")", "]", "}"):
                if not stack or stack[-1][0] != matching_open[ch]:
                    errors.append({"file": rel, "error": f"L{ln}:unmatched_bracket('{ch}')"})
                else:
                    stack.pop()
        for open_br, open_ln in stack:
            errors.append({"file": rel, "error": f"L{open_ln}:unclosed_bracket('{open_br}')"})
    return errors


def gate_3_lua51_execution(
    lua_bin: Path,
    luac_bin: Path,
    resource_root: Path,
    temp_dir: Path,
    require_lua: bool = False,
) -> dict[str, object]:
    t0 = time.perf_counter()
    lua_files = sorted(REPO_ROOT.rglob("*.lua"))
    static_errors = scan_lua51_static(lua_files)

    if not lua_bin.is_file():
        if static_errors:
            return {
                "status": "FAIL",
                "reason": f"Static Lua 5.1 syntax violation(s) found and Lua 5.1 binary unavailable: {lua_bin}",
                "lua_files_static_checked": len(lua_files),
                "static_syntax_errors": static_errors,
                "elapsed_ms": round((time.perf_counter() - t0) * 1000.0, 1),
            }
        if require_lua:
            return {
                "status": "FAIL",
                "reason": f"Missing required Lua 5.1 binary (--require-lua): {lua_bin}",
                "lua_files_static_checked": len(lua_files),
                "static_syntax_errors": [],
                "elapsed_ms": round((time.perf_counter() - t0) * 1000.0, 1),
            }
        return {
            "status": "SKIP_UNAVAILABLE",
            "reason": (
                f"Lua 5.1 binary not installed on host ({lua_bin}); "
                f"all {len(lua_files)} repository .lua files passed static Lua 5.1 syntax checks "
                "(pass --require-lua or --lua51 <path> to enforce live Lua 5.1 execution)."
            ),
            "lua_files_static_checked": len(lua_files),
            "static_syntax_errors": [],
            "runtime_checks": [],
            "elapsed_ms": round((time.perf_counter() - t0) * 1000.0, 1),
        }

    ver_proc = subprocess.run([str(lua_bin), "-v"], capture_output=True, text=True, timeout=10)
    ver_str = (ver_proc.stdout + ver_proc.stderr).strip()
    if "Lua 5.1" not in ver_str:
        return {"status": "FAIL", "reason": f"Expected Lua 5.1, got: {ver_str}"}

    syntax_errors: list[dict[str, str]] = list(static_errors)

    loader_script = temp_dir / "lua51_syntax_loader.lua"
    loader_script.write_text(
        "local f, err = loadfile(arg[1]); if not f then io.stderr:write(tostring(err)); os.exit(1) end\n",
        encoding="utf-8",
    )

    for lf in lua_files:
        rel = lf.relative_to(REPO_ROOT).as_posix()
        r_load = subprocess.run(
            [str(lua_bin), str(loader_script), str(lf)],
            capture_output=True,
            text=True,
            timeout=15,
        )
        if r_load.returncode != 0:
            syntax_errors.append({"file": rel, "error": r_load.stderr.strip()})
            continue
        if luac_bin.is_file():
            r_luac = subprocess.run(
                [str(luac_bin), "-p", str(lf)],
                capture_output=True,
                text=True,
                timeout=15,
            )
            if r_luac.returncode != 0:
                syntax_errors.append({"file": rel, "error": r_luac.stderr.strip()})

    runtime_checks: list[dict[str, object]] = []

    # 1. Render config/combat-feel-hit-freeze.lua with config/combat-feel-rules.json & run test-combat-feel-state.lua
    state_test = TOOLS_DIR / "test-combat-feel-state.lua"
    freeze_lua = REPO_ROOT / "config/combat-feel-hit-freeze.lua"
    rules_json = REPO_ROOT / "config/combat-feel-rules.json"
    if state_test.is_file() and freeze_lua.is_file() and rules_json.is_file():
        sys.path.insert(0, str(TOOLS_DIR))
        import combat_feel_overlay as cfo

        rules = cfo.parse_rules(rules_json)
        native_freeze_file = resource_root / cfo.FREEZE
        if (
            native_freeze_file.is_file()
            and cfo.sha(native_freeze_file.read_bytes()) == cfo.LEGACY_FREEZE_SHA
        ):
            rendered_bytes = cfo.freeze(native_freeze_file.read_bytes(), rules["freeze"])
        else:
            hf = rules["freeze"]
            pairs = (
                "{"
                + ", ".join(f"{{{t}, {c}}}" for t, c in hf["durationCaps"])
                + "}"
            )
            tpl = freeze_lua.read_text(encoding="utf-8")
            body = (
                tpl.replace("__DURATION_CAPS__", pairs)
                .replace("__SPEED_MIN__", str(hf["minimumPlaySpeed"]))
                .replace("__COOLDOWN__", str(hf["maxRetriggerCooldownSeconds"]))
            )
            rendered_bytes = (SYNTHETIC_FREEZE_BIND_PREFIX + "\n" + body).encode("utf-8")

        rendered_path = temp_dir / "rendered_hit_freeze_state.lua"
        rendered_path.write_bytes(rendered_bytes)
        r_st = subprocess.run(
            [str(lua_bin), str(state_test), str(rendered_path)],
            capture_output=True,
            text=True,
            timeout=20,
        )
        runtime_checks.append(
            {
                "name": "test-combat-feel-state.lua",
                "status": "PASS"
                if (r_st.returncode == 0 and "state_lifecycle_ok" in r_st.stdout)
                else "FAIL",
                "output": (r_st.stdout + r_st.stderr).strip(),
            }
        )

    # 2. Execute test-combat-feel-ai.lua against runtime Resource AI scripts when available
    ai_test = TOOLS_DIR / "test-combat-feel-ai.lua"
    const_lua = resource_root / "Common/Script/AIScripts/Constants.lua"
    blocks_lua = resource_root / "Common/Script/AIScripts/AI_TypeBlocks.lua"
    if ai_test.is_file() and const_lua.is_file() and blocks_lua.is_file():
        r_ai = subprocess.run(
            [str(lua_bin), str(ai_test), str(const_lua), str(blocks_lua)],
            capture_output=True,
            text=True,
            timeout=20,
        )
        runtime_checks.append(
            {
                "name": "test-combat-feel-ai.lua",
                "status": "PASS"
                if (r_ai.returncode == 0 and "ai_five_difficulties_ok" in r_ai.stdout)
                else "FAIL",
                "output": (r_ai.stdout + r_ai.stderr).strip(),
            }
        )

    # 3. Execute Formula/*.lua real evaluation in Lua 5.1
    enhance_lua = REPO_ROOT / "Resource/Common/Script/Formula/Enhance.lua"
    getprice_lua = REPO_ROOT / "Resource/Common/Script/Formula/GetPrice.lua"
    disasm_lua = REPO_ROOT / "Resource/Common/Script/Formula/GetDisassembleFee.lua"
    if enhance_lua.is_file() and getprice_lua.is_file() and disasm_lua.is_file():
        pt_candidate = resource_root / "Common/Script/Formula/PriceTable.lua"
        smoke_script = temp_dir / "formula_smoke.lua"
        smoke_script.write_text(LUA_FORMULA_SMOKE, encoding="utf-8")
        r_fm = subprocess.run(
            [
                str(lua_bin),
                str(smoke_script),
                str(pt_candidate) if pt_candidate.is_file() else "",
                str(enhance_lua),
                str(getprice_lua),
                str(disasm_lua),
            ],
            capture_output=True,
            text=True,
            timeout=20,
        )
        runtime_checks.append(
            {
                "name": "formula_overlay_lua51_runtime",
                "status": "PASS"
                if (r_fm.returncode == 0 and "lua51_formula_exec_ok" in r_fm.stdout)
                else "FAIL",
                "output": (r_fm.stdout + r_fm.stderr).strip(),
            }
        )

    # 4. Auto-discover standalone P5 Lua unit test scripts (*test*p5*.lua or *p5*test*.lua)
    for lf in lua_files:
        lname = lf.name.lower()
        if "p5" in lname and "test" in lname:
            r_p5 = subprocess.run(
                [str(lua_bin), str(lf)],
                cwd=str(REPO_ROOT),
                capture_output=True,
                text=True,
                timeout=30,
            )
            runtime_checks.append(
                {
                    "name": lf.relative_to(REPO_ROOT).as_posix(),
                    "status": "PASS" if r_p5.returncode == 0 else "FAIL",
                    "output": (r_p5.stdout + r_p5.stderr).strip()[-400:],
                }
            )

    ok = not syntax_errors and all(c["status"] == "PASS" for c in runtime_checks)
    return {
        "status": "PASS" if ok else "FAIL",
        "lua_version": ver_str,
        "lua_files_compiled": len(lua_files),
        "syntax_errors": syntax_errors,
        "runtime_checks": runtime_checks,
        "elapsed_ms": round((time.perf_counter() - t0) * 1000.0, 1),
    }


# ---- Gate 4: XML/JSON Well-Formedness & Idempotent Overlay Apply/Rollback ----


def _parse_json_no_dup_keys(text: str) -> object:
    def _hook(pairs: list[tuple[str, object]]) -> dict[str, object]:
        seen: set[str] = set()
        out: dict[str, object] = {}
        for k, v in pairs:
            if k in seen:
                raise ValueError(f"Duplicate JSON object key: {k!r}")
            seen.add(k)
            out[k] = v
        return out

    return json.loads(text, object_pairs_hook=_hook)


def _decode_xml_bytes(raw: bytes) -> str:
    if raw.startswith(b"\xff\xfe"):
        return raw[2:].decode("utf-16-le")
    if raw.startswith(b"\xfe\xff"):
        return raw[2:].decode("utf-16-be")
    if raw.startswith(UTF8_BOM):
        return raw[3:].decode("utf-8")
    return raw.decode("utf-8")


def _verify_idempotent_overlay_engine(temp_dir: Path) -> dict[str, object]:
    """Exercise combat_feel_install.py emit -> apply x2 -> rollback x2 -> tamper rejection."""
    sys.path.insert(0, str(TOOLS_DIR))
    import combat_feel_install as cfi
    import combat_feel_overlay as cfo

    sandbox = temp_dir / "idempotent_overlay_sim"
    src_res = sandbox / "orig_resource"
    game_dir = sandbox / "game_client"
    overlay_out = sandbox / "built_overlay"
    src_res.mkdir(parents=True, exist_ok=True)
    game_dir.mkdir(parents=True, exist_ok=True)

    rel_a = cfo.CONSTANTS
    rel_b = cfo.FREEZE
    orig_a = b"-- original constants\r\nAI_ACTIONFAILDELAY = 0.75\r\n"
    new_a = b"-- overlay constants\r\nAI_ACTIONFAILDELAY = 0.55\r\n"
    orig_b = b"-- original state\r\nfunction HitFreeze_OnBind() end\r\n"
    new_b = b"-- overlay state\r\nfunction HitFreeze_OnBind() return true end\r\n"

    for rel, orig_bytes in [(rel_a, orig_a), (rel_b, orig_b)]:
        sp = src_res / rel
        sp.parent.mkdir(parents=True, exist_ok=True)
        sp.write_bytes(orig_bytes)
        gp = game_dir / "Resource" / rel
        gp.parent.mkdir(parents=True, exist_ok=True)
        gp.write_bytes(orig_bytes)

    changes = {rel_a: (orig_a, new_a), rel_b: (orig_b, new_b)}
    report_seed = {"preset": "s10-idempotency-gate", "actions": []}

    cfi.emit(src_res, overlay_out, changes, report_seed)
    cfi.emit(src_res, overlay_out, changes, report_seed)

    backup_1 = cfi.apply(game_dir, overlay_out)
    backup_2 = cfi.apply(game_dir, overlay_out)
    if backup_1 != backup_2:
        raise AssertionError("Second combat_feel_install.apply was not idempotent!")
    if (game_dir / "Resource" / rel_a).read_bytes() != new_a:
        raise AssertionError("Overlay bytes were not written on apply")

    cfi.rollback(game_dir, backup_1)
    cfi.rollback(game_dir, backup_1)
    if (game_dir / "Resource" / rel_a).read_bytes() != orig_a:
        raise AssertionError("Rollback failed to restore exact original bytes for file A")
    if (game_dir / "Resource" / rel_b).read_bytes() != orig_b:
        raise AssertionError("Rollback failed to restore exact original bytes for file B")

    (game_dir / "Resource" / rel_a).write_bytes(b"-- unauthorized user tamper")
    tamper_apply_blocked = False
    try:
        cfi.apply(game_dir, overlay_out)
    except ValueError:
        tamper_apply_blocked = True

    tamper_rollback_blocked = False
    try:
        cfi.rollback(game_dir, backup_1)
    except ValueError:
        tamper_rollback_blocked = True

    if not (tamper_apply_blocked and tamper_rollback_blocked):
        raise AssertionError("Tampered file was not rejected fail-closed!")

    return {
        "emit_repeatable": True,
        "apply_idempotent_2x": True,
        "rollback_idempotent_2x": True,
        "byte_for_byte_restored": True,
        "tamper_fail_closed": True,
    }


def gate_4_xml_json_and_overlay_manifest(
    temp_dir: Path, stage2_full: bool, strict: bool
) -> dict[str, object]:
    t0 = time.perf_counter()
    xml_files = sorted(
        list(REPO_ROOT.rglob("*.xml")) + list(REPO_ROOT.rglob("*.camerashakeinfo"))
    )
    json_files = sorted(REPO_ROOT.rglob("*.json"))

    xml_errors: list[dict[str, str]] = []
    for xf in xml_files:
        rel = xf.relative_to(REPO_ROOT).as_posix()
        raw = xf.read_bytes()
        try:
            text = _decode_xml_bytes(raw)
            if re.search(r"<!\s*(?:DOCTYPE|ENTITY)\b", text, re.IGNORECASE):
                xml_errors.append({"file": rel, "error": "forbidden_dtd_or_xxe_entity"})
                continue
            cleaned = re.sub(r"^<\?xml[^>]*\?>", "", text, count=1).lstrip()
            ET.fromstring(cleaned)
        except Exception as exc:
            xml_errors.append({"file": rel, "error": str(exc)})

    json_errors: list[dict[str, str]] = []
    for jf in json_files:
        rel = jf.relative_to(REPO_ROOT).as_posix()
        try:
            txt = jf.read_text(encoding="utf-8-sig")
            _parse_json_no_dup_keys(txt)
        except Exception as exc:
            json_errors.append({"file": rel, "error": str(exc)})

    manifest_path = REPO_ROOT / "overlay.sha256"
    manifest_format_errors: list[str] = []
    manifest_missing_files: list[str] = []
    manifest_sha_mismatches: list[dict[str, str]] = []
    expected_map: dict[str, str] = {}

    if not manifest_path.is_file():
        manifest_format_errors.append("overlay.sha256 missing at repo root")
    else:
        for ln_no, line in enumerate(
            manifest_path.read_text(encoding="utf-8", errors="replace").splitlines(), 1
        ):
            if not line.strip():
                continue
            m = re.fullmatch(r"([0-9a-f]{64})  (.+)", line)
            if not m:
                manifest_format_errors.append(f"L{ln_no}:invalid_format")
                continue
            sha_hex, rel_path = m.group(1), m.group(2)
            if rel_path in expected_map:
                manifest_format_errors.append(f"L{ln_no}:duplicate_entry({rel_path})")
                continue
            expected_map[rel_path] = sha_hex
            src_file = REPO_ROOT / (
                "tools/templates/systemconfig.xml"
                if rel_path == "kritika_test/systemconfig.xml"
                else rel_path
            )
            if not src_file.is_file():
                manifest_missing_files.append(rel_path)
            else:
                actual_sha = hashlib.sha256(src_file.read_bytes()).hexdigest()
                if actual_sha != sha_hex:
                    manifest_sha_mismatches.append(
                        {"file": rel_path, "expected": sha_hex, "actual": actual_sha}
                    )

    unlisted_overlay_files: list[str] = []
    for sub in ("kritika_test", "Resource"):
        sub_dir = REPO_ROOT / sub
        if not sub_dir.is_dir():
            continue
        for item in sorted(sub_dir.rglob("*")):
            if not item.is_file() or item.name == ".gitkeep":
                continue
            rel = item.relative_to(REPO_ROOT).as_posix()
            if rel == "kritika_test/systemconfig.xml":
                continue
            if rel.startswith(
                (
                    "kritika_test/combat_feel_overlay/",
                    "kritika_test/combat_feel_backups/",
                    "kritika_test/.combat-feel.lock/",
                )
            ):
                continue
            if rel not in expected_map:
                unlisted_overlay_files.append(rel)

    idempotency_result = _verify_idempotent_overlay_engine(temp_dir)

    wrapper_test_result: dict[str, object] = {"executed": False, "status": "SKIPPED_MISSING"}
    wrapper_test_script = TOOLS_DIR / "test-server-wrappers.py"
    if wrapper_test_script.is_file():
        r_wrap = subprocess.run(
            [sys.executable, str(wrapper_test_script)],
            cwd=str(REPO_ROOT),
            capture_output=True,
            text=True,
            timeout=60,
        )
        wrapper_test_result = {
            "executed": True,
            "status": "PASS" if r_wrap.returncode == 0 else "FAIL",
            "returncode": r_wrap.returncode,
            "output": (r_wrap.stdout + r_wrap.stderr).strip()[:400],
        }

    overlay_ps1_test_result: dict[str, object] = {"executed": False, "status": "SKIPPED_NON_WINDOWS"}
    overlay_test_script = TOOLS_DIR / "test-overlay.ps1"
    if os.name == "nt" and overlay_test_script.is_file():
        win_ps = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32/WindowsPowerShell/v1.0/powershell.exe"
        if win_ps.is_file():
            r_ov = subprocess.run(
                [str(win_ps), "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(overlay_test_script)],
                cwd=str(REPO_ROOT),
                capture_output=True,
                text=True,
                timeout=120,
            )
            overlay_ps1_test_result = {
                "executed": True,
                "status": "PASS" if r_ov.returncode == 0 else "FAIL",
                "returncode": r_ov.returncode,
                "output": (r_ov.stdout + r_ov.stderr).strip()[-500:],
            }

    warnings: list[str] = []
    failures: list[str] = []
    if xml_errors:
        failures.append(f"{len(xml_errors)} XML well-formedness/XXE error(s)")
    if json_errors:
        failures.append(f"{len(json_errors)} JSON well-formedness/duplicate-key error(s)")
    if manifest_format_errors:
        failures.append(f"{len(manifest_format_errors)} overlay.sha256 format error(s)")
    if wrapper_test_result.get("status") == "FAIL":
        failures.append("tools/test-server-wrappers.py failed")
    if overlay_ps1_test_result.get("status") == "FAIL":
        failures.append("tools/test-overlay.ps1 failed")
    if manifest_sha_mismatches:
        msg = f"{len(manifest_sha_mismatches)} overlay.sha256 SHA-256 mismatch(es)"
        if stage2_full or strict:
            failures.append(msg)
        else:
            warnings.append(f"[Stage1-Baseline] {msg}")
    if manifest_missing_files or unlisted_overlay_files:
        msg = (
            f"overlay.sha256 drift: missing_on_disk={len(manifest_missing_files)}, "
            f"unlisted_files={len(unlisted_overlay_files)}"
        )
        if stage2_full or strict:
            failures.append(msg)
        else:
            warnings.append(f"[Stage1-Baseline] {msg}")

    return {
        "status": "PASS" if not failures else "FAIL",
        "xml_scanned": len(xml_files),
        "xml_errors": xml_errors,
        "json_scanned": len(json_files),
        "json_errors": json_errors,
        "overlay_manifest": {
            "entries_count": len(expected_map),
            "format_errors": manifest_format_errors,
            "missing_on_disk": manifest_missing_files,
            "sha256_mismatches": manifest_sha_mismatches,
            "unlisted_overlay_files": unlisted_overlay_files,
        },
        "idempotent_apply_rollback_simulation": idempotency_result,
        "test_server_wrappers": wrapper_test_result,
        "test_overlay_ps1": overlay_ps1_test_result,
        "warnings": warnings,
        "failures": failures,
        "elapsed_ms": round((time.perf_counter() - t0) * 1000.0, 1),
    }


# ---- Gate 5: >10 MiB / Forbidden Binaries / Secrets / Fake Claims ----


def gate_5_redline_scan(pending: set[str], tracked: set[str]) -> dict[str, object]:
    t0 = time.perf_counter()
    git_visible = pending | tracked
    oversized: list[dict[str, object]] = []
    forbidden_bins: list[dict[str, object]] = []
    secret_hits: list[dict[str, object]] = []
    fake_perf_hits: list[dict[str, object]] = []
    scanned = 0

    for path in sorted(REPO_ROOT.rglob("*")):
        if not path.is_file():
            continue
        rel = path.relative_to(REPO_ROOT).as_posix()
        if rel.startswith(".git/") or "/__pycache__/" in "/" + rel:
            continue
        scanned += 1
        sz = path.stat().st_size

        if sz > MAX_WORKTREE_FILE_BYTES:
            oversized.append(
                {"file": rel, "bytes": sz, "mib": round(sz / (1024 * 1024), 3)}
            )

        ext = path.suffix.lower()
        if ext in FORBIDDEN_EXTENSIONS:
            forbidden_bins.append(
                {
                    "file": rel,
                    "ext": ext,
                    "bytes": sz,
                    "git_pending_or_tracked": rel in git_visible,
                }
            )

        if sz > 4 * 1024 * 1024:
            continue

        if ext in {
            ".ps1",
            ".cmd",
            ".bat",
            ".cs",
            ".lua",
            ".py",
            ".xml",
            ".json",
            ".md",
            ".ini",
            ".vdf",
            ".txt",
            ".yml",
            ".yaml",
        }:
            text = path.read_text(encoding="utf-8", errors="replace")
            for rule_name, pat in SECRET_PATTERNS:
                m = pat.search(text)
                if m:
                    secret_hits.append(
                        {
                            "file": rel,
                            "rule": rule_name,
                            "match_prefix": m.group(0)[:12] + "...",
                        }
                    )
            if rel not in SCANNER_SELF_FILES and (ext == ".md" or rel in pending):
                for rule_name, pat in FAKE_PERF_PATTERNS:
                    m = pat.search(text)
                    if m:
                        fake_perf_hits.append(
                            {
                                "file": rel,
                                "rule": rule_name,
                                "snippet": m.group(0)[:80],
                            }
                        )

    ok = (
        not oversized
        and not forbidden_bins
        and not secret_hits
        and not fake_perf_hits
    )
    return {
        "status": "PASS" if ok else "FAIL",
        "scanned_worktree_files": scanned,
        "git_pending_or_modified_count": len(pending),
        "oversized_gt_10mib": oversized,
        "forbidden_binary_files": forbidden_bins,
        "hardcoded_secret_hits": secret_hits,
        "fabricated_perf_claim_hits": fake_perf_hits,
        "elapsed_ms": round((time.perf_counter() - t0) * 1000.0, 1),
    }


def run_overlay_gate(args: argparse.Namespace) -> dict[str, object]:
    t0 = time.perf_counter()
    stage2_full = bool(args.stage2_full)
    strict = bool(args.strict) or stage2_full
    base_temp = Path(args.temp_dir).resolve()
    run_temp = base_temp / f"overlay_gate_{uuid.uuid4().hex[:8]}"

    try:
        run_temp.mkdir(parents=True, exist_ok=True)
        pending, tracked = git_pending_and_tracked(REPO_ROOT)

        g1 = gate_1_ps51_and_cmd_scan(pending)
        g2 = gate_2_csharp5_scan(run_temp)
        g3 = gate_3_lua51_execution(
            Path(args.lua),
            Path(args.luac),
            Path(args.resource_root).resolve(),
            run_temp,
            require_lua=bool(args.require_lua),
        )
        g4 = gate_4_xml_json_and_overlay_manifest(run_temp, stage2_full, strict)
        g5 = gate_5_redline_scan(pending, tracked)

        gates = {
            "1_powershell51_and_cmd_compliance": g1,
            "2_csharp5_static_syntax": g2,
            "3_lua51_real_execution": g3,
            "4_xml_json_and_idempotent_overlay": g4,
            "5_git_redline_secrets_and_fake_perf": g5,
        }
        skipped_gates = [name for name, g in gates.items() if g["status"] == "SKIP_UNAVAILABLE"]
        overall_ok = all(
            g["status"] == "PASS"
            or (name == "3_lua51_real_execution" and g["status"] == "SKIP_UNAVAILABLE" and not args.require_lua)
            for name, g in gates.items()
        )
        return {
            "gate": "kritika123_p5_master_overlay_gate",
            "date": datetime.date.today().isoformat(),
            "platform": sys.platform,
            "mode": "stage2-full" if stage2_full else "stage1-baseline",
            "strict": strict,
            "overall_status": "PASS" if overall_ok else "FAIL",
            "gates_skipped_unavailable": skipped_gates,
            "gates": gates,
            "total_elapsed_ms": round((time.perf_counter() - t0) * 1000.0, 2),
        }
    finally:
        cleanup_path_tree(run_temp)
        if base_temp == DEFAULT_TEMP_ROOT and base_temp.is_dir():
            if not any(base_temp.iterdir()):
                try:
                    base_temp.rmdir()
                except OSError:
                    pass


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    mode_grp = ap.add_mutually_exclusive_group()
    mode_grp.add_argument(
        "--stage1-baseline",
        action="store_true",
        help="Run Stage 1 baseline overlay gate",
    )
    mode_grp.add_argument(
        "--stage2-full",
        action="store_true",
        help="Run Stage 2 full P5 audit overlay gate (strict manifest & zero-drift)",
    )
    ap.add_argument(
        "--strict",
        action="store_true",
        help="Promote baseline manifest drift warnings to hard FAIL",
    )
    ap.add_argument(
        "--lua",
        "--lua51",
        dest="lua",
        default=str(DEFAULT_LUA51),
        help="Path to genuine Lua 5.1 interpreter",
    )
    ap.add_argument(
        "--luac",
        default=str(DEFAULT_LUAC51),
        help="Path to Lua 5.1 bytecode compiler",
    )
    ap.add_argument(
        "--require-lua",
        action="store_true",
        help="Fail Gate 3 if a native lua5.1 binary is unavailable instead of reporting SKIP_UNAVAILABLE",
    )
    ap.add_argument(
        "--resource-root",
        default=str(DEFAULT_RESOURCE_ROOT),
        help="Path to unpacked reference Resource directory",
    )
    ap.add_argument(
        "--temp-dir",
        default=str(DEFAULT_TEMP_ROOT),
        help="Isolated temporary directory outside repo (cleaned 100%% on exit)",
    )
    ap.add_argument(
        "--json-out",
        default=None,
        help="Optional output path for structured JSON gate report",
    )
    args = ap.parse_args()

    report = run_overlay_gate(args)
    report["temp_cleanup_verified"] = not Path(args.temp_dir).exists() or (
        Path(args.temp_dir).is_dir()
        and not any(Path(args.temp_dir).glob("overlay_gate_*"))
    )

    encoded = json.dumps(report, ensure_ascii=False, indent=2) + "\n"
    if args.json_out:
        out_p = Path(args.json_out).resolve()
        out_p.parent.mkdir(parents=True, exist_ok=True)
        out_p.write_text(encoded, encoding="utf-8")
    sys.stdout.write(encoded)
    return 0 if report["overall_status"] == "PASS" else 1


if __name__ == "__main__":
    raise SystemExit(main())
