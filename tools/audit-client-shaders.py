#!/usr/bin/env python3
"""Inspect the three legacy FX files offline; optionally run official FXC on Windows."""

import argparse
import hashlib
import os
import re
import subprocess
import tempfile
from pathlib import Path

from p4_engine import digest, manifest_json, no_links, require, source_only

NAMES = ("DamageFont.fx", "Silhouette.fx", "Texture.fx")
ENTRY = re.compile(r"\bPixelShader\s*=\s*compile\s+(ps_[0-9_a-z]+)\s+([A-Za-z_]\w*)\s*\(")
SLOT = re.compile(r"approximately\s+(\d+)\s+instruction slots?\s+used", re.I)


def inspect(path):
    require(path.stat().st_size <= 128 * 1024, "shader source too large")
    text = path.read_bytes().decode("latin1")
    includes = re.findall(r'(?m)^[ \t]*#include[ \t]+"([^"]+)"', text)
    cleaned = re.sub(r"/\*[\s\S]*?\*/|//[^\r\n]*", "", text)
    match = ENTRY.search(cleaned)
    require(
        match is not None and match[1] == "ps_2_0" and len(list(ENTRY.finditer(cleaned))) == 1,
        f"unexpected pixel shader entry: {path.name}",
    )
    body = re.search(
        r"\b" + re.escape(match[2]) + r"\s*\([^)]*\)\s*:\s*\w+\s*\{([^{}]+)\}", cleaned, re.S
    )
    require(body is not None, "unable to isolate source-level pixel entry")
    value = body[1]
    return {
        "sha256": digest(path),
        "bytes": path.stat().st_size,
        "includes": includes,
        "profile": match[1],
        "entry": match[2],
        "tex2d_sites": len(re.findall(r"\btex2D\s*\(", value)),
        "pow_sites": len(re.findall(r"\bpow\s*\(", value)),
        "multiply_operators": value.count("*"),
        "native_instruction_slots": None,
        "source_preserved": True,
    }


def compile_exact(fxc, path, row):
    # FXC reads the file at its original relative include location. No source or
    # texture is modified, and output assembly is kept in a temporary directory.
    with tempfile.TemporaryDirectory(prefix="kritika-fxc-") as work:
        asm = Path(work) / "native.asm"
        obj = Path(work) / "native.bin"
        args = [
            str(fxc),
            "/nologo",
            "/O3",
            "/T",
            row["profile"],
            "/E",
            row["entry"],
            "/Fc",
            str(asm),
            "/Fo",
            str(obj),
            str(path),
        ]
        proc = subprocess.run(args, cwd=path.parent, capture_output=True, check=False, timeout=45)
        require(
            proc.returncode == 0 and asm.is_file() and obj.is_file(),
            f"native FXC failed for {path.name}; check the original includes and the legacy SDK",
        )
        listing = asm.read_text(encoding="utf-8", errors="replace")
        m = SLOT.search(listing)
        require(m is not None, "FXC listing had no instruction-slot line")
        row["native_instruction_slots"] = int(m[1])
        row["fxc_bytecode_sha256"] = digest(obj)
        row["fxc_assembly_sha256"] = hashlib.sha256(asm.read_bytes()).hexdigest()


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--resource-root", type=Path, required=True)
    ap.add_argument("--fxc", type=Path, help="installed official legacy-capable fxc.exe (Windows only)")
    ap.add_argument("--output", type=Path)
    args = ap.parse_args()
    root = no_links(args.resource_root)
    folder = root / "AppleMain/ClientShaders"
    fxc = no_links(args.fxc) if args.fxc else None
    if fxc is not None:
        require(
            os.name == "nt" and fxc.name.casefold() == "fxc.exe" and fxc.is_file(),
            "native instruction count requires an official Windows fxc.exe",
        )
    result = {}
    for name in NAMES:
        path = source_only(folder, name)
        row = inspect(path)
        if fxc:
            compile_exact(fxc, path, row)
        result[name] = row
    doc = {
        "schema": 1,
        "shader_files": result,
        "scope": "original FX sources only; exact engine runtime/GPU output is not simulated",
    }
    if fxc:
        doc["fxc_sha256"] = digest(fxc)
    if args.output:
        dest = no_links(args.output)
        require(root not in dest.parents, "report cannot overwrite or modify Resource")
        dest.write_bytes(manifest_json(doc))
    else:
        print(manifest_json(doc).decode(), end="")


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, subprocess.TimeoutExpired) as exc:
        raise SystemExit(f"shader audit refused: {exc}") from None
