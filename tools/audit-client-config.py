#!/usr/bin/env python3
"""Read-only static inventory for the reference PE32 client's option/config literal register.
Requires pefile and capstone. Does not execute the target or print credentials, endpoints,
private paths or non-tuning defaults. Unresolved registrations are explicit.
"""

import argparse
import collections
import hashlib
import json
import re
import xml.etree.ElementTree as ET
from pathlib import Path

BUILD = "89c09408c06ae749b5a3cfa353d476869e3c870f6c71744cdabab2e5ad5b2cd9"
SAFE_SECTIONS = {
    "ui",
    "sdb",
    "audio",
    "camera",
    "window",
    "logging",
    "render",
    "graphics",
    "video",
    "texture",
    "fps",
}
SAFE_DEFAULT = re.compile(
    r"(?i)(?:true|false|[+-]?\d+(?:\.\d+)?|\([^()A-Za-z]{1,36}\)|[\w.-]{1,50}\.(?:swf|xml|apl|log))$"
)
IDENT = re.compile(r"[A-Za-z][A-Za-z0-9_.-]{0,100}\Z")


def display_safe_default(default):
    if SAFE_DEFAULT.fullmatch(default or ""):
        return default
    if default == "":
        return "(empty)"
    return "(not shown)"


def scan_registered_fields(insns, wz):
    calls = 0
    rows = []
    missing = []
    literals = []
    ctors = []
    sections = collections.Counter()
    for va, _n, op, arg in insns(0x449AA0, 0x45CAE4):
        if op == "push" and arg.startswith("0x"):
            v = int(arg, 16)
            s = wz(v)
            if s is not None:
                literals.append((va, s))
        if op == "call" and arg == "0x4037e0":
            ctors.append(literals[-1] if literals and va - literals[-1][0] <= 36 else None)
        if op != "call" or arg != "0x4495d0":
            continue
        calls += 1
        # All three local strings must be constructed in THIS registration block.
        # The final pushed wide string is the default, after construction of section and key.
        picked = ctors[-3:]
        if len(picked) == 3 and all(x is not None for x in picked) and literals:
            (_, key), (_, section) = picked[1], picked[2]
            default_at, default = literals[-1]
            if IDENT.fullmatch(section) and IDENT.fullmatch(key) and default_at > picked[2][0]:
                sections[section] += 1
                if section.casefold() in SAFE_SECTIONS:
                    public_default = display_safe_default(default)
                    rows.append(
                        {
                            "section": section,
                            "key": key,
                            "default": public_default,
                            "register_va": hex(va),
                            "key_push_va": hex(picked[1][0]),
                            "default_push_va": hex(default_at),
                        }
                    )
            else:
                missing.append(hex(va))
        else:
            missing.append(hex(va))
        ctors = []
        literals = []
    return calls, rows, missing, sections


def scan_option_fields(insns, wz):
    # Isolate the option serializer separately. Each entry here is an identifier literal passed
    # to the serializer, not proof of a numerical default. Read/write twins remain separate.
    options = {}

    def xmllabel(value):
        return bool(value and IDENT.fullmatch(value) and value not in ("true", "false"))

    for va, _n, op, arg in insns(0xD83740, 0xD83AEE):
        if op == "push" and arg.startswith("0x"):
            name = wz(int(arg, 16))
            if xmllabel(name):
                options.setdefault(name, {"writer_push_va": [], "reader_probe_va": []})[
                    "writer_push_va"
                ].append(hex(va))
    # In this reader a late-bound lookup on ESI is followed by cmp al,1. A second
    # matching push in the same short block participates in the typed value read.
    reader = list(insns(0xD856C0, 0xD87854))
    for i, (va, _n, op, arg) in enumerate(reader):
        if op != "push" or not arg.startswith("0x"):
            continue
        name = wz(int(arg, 16))
        if not xmllabel(name):
            continue
        if any(x[2] == "cmp" and x[3] == "al, 1" for x in reader[i + 1 : i + 5]) and any(
            y[2] == "push" and y[3] == arg for y in reader[i + 1 : i + 15]
        ):
            options.setdefault(name, {"writer_push_va": [], "reader_probe_va": []})[
                "reader_probe_va"
            ].append(hex(va))
    return options


def audit(path):
    import pefile
    from capstone import Cs, CS_ARCH_X86, CS_MODE_32

    if path.stat().st_size != 47505920:
        raise ValueError("unrecognised reference build; no addresses will be reused")
    raw = path.read_bytes()
    if hashlib.sha256(raw).hexdigest() != BUILD:
        raise ValueError("unrecognised reference build; no addresses will be reused")
    pe = pefile.PE(data=raw, fast_load=True)
    base = pe.OPTIONAL_HEADER.ImageBase
    image = pe.get_memory_mapped_image()

    def wz(v):
        p = v - base
        if p < 0 or p + 2 > len(image):
            return None
        for i in range(p, min(p + 240, len(image) - 1), 2):
            if image[i : i + 2] == b"\0\0":
                try:
                    return image[p:i].decode("utf-16le")
                except UnicodeDecodeError:
                    return None
        return None

    md = Cs(CS_ARCH_X86, CS_MODE_32)

    def insns(s, e):
        return md.disasm_lite(image[s - base : e - base], s)

    calls, rows, missing, sections = scan_registered_fields(insns, wz)
    options = scan_option_fields(insns, wz)
    return {
        "build_sha256": BUILD,
        "registrar_va": "0x4495d0",
        "scanned_register_calls": calls,
        "identified_calls": sum(sections.values()),
        "unresolved_register_calls": missing,
        "sections_identified": len(sections),
        "tuning_registrations": rows,
        "option_fields": options,
        "limits": (
            "Only the identified register block and identified option reader/writer are enumerated; "
            "not all runtime XML accesses are registrations. Non-tuning defaults intentionally "
            "omitted."
        ),
    }


def add_profile(report, path):
    if not path.is_file() or path.stat().st_size > 1024**2:
        raise ValueError("missing or oversized local profile")
    raw = path.read_bytes()
    if b"<!DOCTYPE" in raw.replace(b"\0", b"").upper():
        raise ValueError("DTD not accepted")
    root = ET.fromstring(raw)
    opt = root.find("Option")
    if opt is None:
        raise ValueError("expected an allm/Option profile")
    rows = {}
    for element in opt:
        value = element.get("value", "")
        if element.tag in report["option_fields"] and SAFE_DEFAULT.fullmatch(value):
            rows[element.tag] = value
    report["local_profile_values_not_native_defaults"] = rows


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--exe", type=Path, required=True)
    p.add_argument("--profile", type=Path)
    a = p.parse_args()
    try:
        report = audit(a.exe)
        if a.profile:
            add_profile(report, a.profile)
        print(json.dumps(report, indent=2))
    except (ImportError, ValueError, OSError, ET.ParseError) as e:
        p.exit(2, f"audit unavailable: {e}\n")


if __name__ == "__main__":
    main()
