#!/usr/bin/env python3
"""Stage an original and patched shader include graph; optionally compile both with Windows SDK FXC."""

import argparse
import os
from pathlib import Path, PurePosixPath
import re
import subprocess

from p6_assets import digest, inspect_package, js, key
from combat_feel_install import checked
from p6_vfx_compiler import shader_text


SOURCE_SUFFIXES = {".ascp", ".fx", ".fxh", ".hlsl", ".h"}
HEADER_LIMIT = 2 << 20
SOURCE_BUDGET = 32 << 20
SLOT = re.compile(rb"approximately\s+(\d+)\s+instruction slots?\s+used", re.I)


def file_at(root, name):
    f = checked(root, name)
    if (
        Path(name).suffix.casefold() not in SOURCE_SUFFIXES
        or not f.is_file()
        or not 0 < f.stat().st_size <= HEADER_LIMIT
    ):
        raise ValueError("unsupported shader source: " + name)
    return f.read_bytes()


def include_name(owner, reference):
    if "\\" in reference:
        reference = reference.replace("\\", "/")
    joined = PurePosixPath(owner).parent.joinpath(reference)
    pieces = []
    if joined.is_absolute() or ":" in reference:
        raise ValueError("absolute shader include is not auditable")
    for p in joined.parts:
        if p == "..":
            if not pieces:
                raise ValueError("include escapes the Resource root")
            pieces.pop()
        else:
            pieces.append(p)
    return key("/".join(pieces))


def shaders_root(path):
    if path.casefold().startswith("applemain/shaders/"):
        return "applemain/shaders/"
    if path.casefold().startswith("shaders/"):
        return "shaders/"
    raise ValueError("specify a host shader within the loose Shaders source tree")


def graph(root, host):
    target = shaders_root(host)
    files = {}
    pending = [host]
    total = 0
    while pending:
        name = pending.pop()
        if name in files:
            continue
        if not name.casefold().startswith(target):
            raise ValueError("include escapes the selected shader subtree: " + name)
        content = file_at(root, name)
        files[name] = content
        total += len(content)
        if total > SOURCE_BUDGET or len(files) > 4096:
            raise ValueError("shader graph budget exceeded")
        text, mask, _ = shader_text(content)
        for match in re.finditer(r"(?m)^[ \t]*#[ \t]*include\b[^\r\n]*", mask):
            directive = text[match.start() : match.end()].strip()
            literal = re.match(r'#\s*include\s*"([^"\r\n]+)"', directive)
            if not literal:
                raise ValueError("non-literal/local include at " + name)
            pending.append(include_name(name, literal[1]))
    return files


def candidates(bundle):
    return [
        r
        for r in inspect_package(bundle)
        if r["path"].casefold()
        in {
            "applemain/shaders/code/particlepixelvariable.ascp",
            "shaders/code/particlepixelvariable.ascp",
        }
    ]


def build_pair(args):
    source = args.resource_root.resolve(strict=True)
    output = args.out.resolve()
    if output == source or source in output.parents or output.exists():
        raise ValueError("output must be a fresh directory outside the source tree")
    host = key(args.host)
    rows = candidates(args.bundle)
    if len(rows) != 1:
        raise ValueError("expected a single approved ParticlePixelVariable source edit")
    row = rows[0]
    original = graph(source, host)
    rel = row["path"]
    matches = [name for name in original if name.casefold() == rel.casefold()]
    if len(matches) != 1 or digest(original[matches[0]]) != row["before"]:
        raise ValueError(
            "the selected shader host does not close over the matching original particle sampler"
        )
    graph_key = matches[0]
    edited = checked(args.bundle, "Resource/" + rel).read_bytes()
    if digest(edited) != row["after"]:
        raise ValueError("edited shader digest drift")
    shader_text(edited)
    report = {
        "original": row["before"],
        "tuned": row["after"],
        "host": host,
        "profile": args.profile,
        "entry": args.entry,
        "graph_source_files": len(original),
        "gpu_measured": False,
        "fxc_native_executed": False,
    }
    output.mkdir()
    for label, payload in (("original", original), ("tuned", {**original, graph_key: edited})):
        for name, raw in payload.items():
            f = checked(output, label + "/" + name)
            f.parent.mkdir(parents=True, exist_ok=True)
            f.write_bytes(raw)
    return output, report


def compile_both(root, args, doc, fxc):
    outputs = {}
    for label in ("original", "tuned"):
        host = checked(root, label + "/" + args.host)
        obj = root / (label + ".bin")
        asm = root / (label + ".asm")
        run = subprocess.run(
            [
                str(fxc),
                "/nologo",
                "/T",
                args.profile,
                "/E",
                args.entry,
                "/O3",
                "/Fo",
                str(obj),
                "/Fc",
                str(asm),
                str(host),
            ],
            cwd=host.parent,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            timeout=60,
        )
        (root / (label + ".log")).write_bytes(run.stdout)
        if run.returncode or not obj.is_file() or not asm.is_file():
            raise ValueError(f"FXC failed for {label}; see its saved log and keep the source untouched")
        match = SLOT.search(asm.read_bytes())
        outputs[label] = {
            "object_sha256": digest(obj.read_bytes()),
            "assembly_sha256": digest(asm.read_bytes()),
            "instruction_slots": int(match[1]) if match else None,
            "fxc_exit": run.returncode,
        }
    doc.update(fxc_native_executed=True, results=outputs)
    return doc


def main():
    p = argparse.ArgumentParser(description=__doc__)
    for arg in ("resource-root", "bundle", "out"):
        p.add_argument("--" + arg, type=Path, required=True)
    p.add_argument("--host", required=True)
    p.add_argument("--entry", required=True)
    p.add_argument("--profile", choices=("ps_2_0", "ps_2_a", "ps_2_b", "ps_3_0"), required=True)
    p.add_argument("--fxc", type=Path)
    p.add_argument("--prepare-only", action="store_true")
    args = p.parse_args()
    if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]{0,127}", args.entry):
        p.error("expected a concrete pixel-shader entry symbol")
    if not args.prepare_only:
        if (
            os.name != "nt"
            or not args.fxc
            or args.fxc.name.casefold() != "fxc.exe"
            or not args.fxc.is_file()
        ):
            p.error(
                "use an installed Windows SDK fxc.exe, or --prepare-only without executing a shader compiler"
            )
        args.fxc = args.fxc.resolve(strict=True)
    root, report = build_pair(args)
    if not args.prepare_only:
        report = compile_both(root, args, report, args.fxc)
    (root / "audit.json").write_bytes(js(report))
    print(js(report).decode(), end="")


if __name__ == "__main__":
    main()
