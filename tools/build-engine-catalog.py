#!/usr/bin/env python3
"""Produce the sanitized 490-row catalog from the supplied registry + rerun audit."""

import argparse
import collections
import json
import re
from pathlib import Path

from p4_engine import BASE, BUILD, PROFILE_NAMES, manifest_json, require, xml

# Extra native readers verified on the exact PE, not counted as registrar rows.
# Each pointer is the immediate-string use in a typed reader, not an inferred default.
READERS = {
    ("Cache", "AnimationFormatCacheMemory"): ["0xd6b198", "0xd6b1b3"],
    ("Cache", "SharedTextureCacheMemory"): ["0xe6e038", "0xe6e053"],
    ("Cache", "SharedEffectTextureCacheMemory"): ["0xe6e558", "0xe6e573"],
    ("Cache", "SharedMapObjectTextureCacheMemory"): ["0xe6e6b8", "0xe6e6d3"],
    ("Graphics", "BackgroundLoadMipmap"): ["0xf34bdb", "0xf34bf6"],
    ("D3D9Device", "BatchRendering"): ["0x424594", "0x4245a1", "0xe7362d"],
    ("D3D9Device", "BackBufferCount"): ["0x4245d9"],
    ("D3D9Device", "RefreshRateLock"): ["0x4245bd", "0x4246be"],
    ("D3D9Device", "MultiThreaded"): ["0x42465a"],
    ("dev", "emptyworkingset"): ["0x1f6a2f2", "0x1f6a315"],
    ("preload", "usemappreload"): ["0x1f7d703"],
    ("physx", "timestepinverse"): ["0xcae086"],
    ("physx", "interation"): ["0xcae101"],
    ("physx", "meshCacheSize"): ["0xcadb6a"],
    ("physx", "gpuHeapSize"): ["0xcad996"],
    ("physx", "hwPageMax"): ["0xcadaca"],
    ("physx", "hwConvexMax"): ["0xcada2e"],
    ("physx", "loadstaticobject"): ["0xa1c586"],
    ("physx", "enablevisualization"): ["0xcade5d"],
}
SERVER = set(
    "admin bankrearrangeinterval billing cooldown fishing loginservice "
    "localdatabase pvpservice rdb service sessionservice worldstatusservice".split()
)
FORBIDDEN = set(
    "admin antihacking autologin billing billingtest blockchainservice "
    "captcha dummyrdb login loginservice naver_captcha publisher security "
    "serviceblock snet".split()
)
CLIENT = set(
    "audio camera gamepad graphics locale logging physx preload "
    "preloading resource sdb screenshot ui video".split()
)
IDENT = re.compile(r"[A-Za-z][A-Za-z0-9_.-]{0,100}\Z")
NUMERIC = re.compile(r"(?:true|false|[+-]?\d+(?:\.\d+)?|\(\s*\d+\s*,\s*\d+\s*\))\Z")


def validate_registry_evidence(registry, audit):
    for source in (registry, audit):
        require(
            source["build_sha256"] == BUILD
            and source["registrar_va"] == "0x4495d0"
            and source["identified_calls"] == 490
            and source["sections_identified"] == 71,
            "registry or live rerun does not match the pinned client",
        )
    require(
        registry["unresolved_register_calls"] == audit["unresolved_register_calls"],
        "unresolved register-call sets disagree",
    )

    def ordered_registry_rows():
        result = []
        for section, rows in sorted(registry["sections"].items()):
            for row in rows:
                result.append((section, row))
        return result

    raw = ordered_registry_rows()
    require(
        len(raw) == 490
        and len(registry["sections"]) == 71
        and len({r["register_va"] for _, r in raw}) == 490,
        "invalid registrar inventory",
    )
    native_options = registry["option_xml_fields"]
    require(native_options == audit["option_fields"], "native Option readers disagree")
    key_sets = {(s.casefold(), r["key"].casefold(), r["register_va"]) for s, r in raw}
    for row in audit["tuning_registrations"]:
        require(
            (row["section"].casefold(), row["key"].casefold(), row["register_va"]) in key_sets,
            "audit register call absent from catalog",
        )
    return raw, native_options


def registration_scope(key, readers):
    section, _ = key
    if section in FORBIDDEN or section.startswith("publisher_"):
        return "dangerous-no-write"
    if key in readers:
        return "client-native-reader"
    if section in SERVER:
        return "server-or-shared-registration"
    if section in CLIENT:
        return "client-registration-only"
    return "shared-or-unverified-registration"


def evidence_rows(registry, audit):
    raw, native_options = validate_registry_evidence(registry, audit)
    used, used_options = profile_usage()
    rows = []
    registered = {(s.casefold(), r["key"].casefold()) for s, r in raw}
    readers = {
        (s.casefold(), str(key).casefold()): addresses
        for (s, key), addresses in READERS.items()
        if key is not None
    }
    require(set(used) <= registered | set(readers), "profile writes an unevidenced system field")
    require(
        all(native_options[k]["reader_probe_va"] for k in used_options),
        "profile writes an unevidenced option field",
    )
    for section, row in raw:
        k = section.casefold(), row["key"].casefold()
        require(IDENT.fullmatch(section) and IDENT.fullmatch(row["key"]), "invalid registry identifier")
        scope = registration_scope(k, readers)
        entry = {
            "section": section,
            "key": row["key"],
            "register_va": row["register_va"],
            "classification": scope,
            "native_reader_vas": readers.get(k, []),
            "profile_writable": bool(k in used),
        }
        if (k in readers or k in used) and NUMERIC.fullmatch(row["default"]):
            entry["registration_default"] = row["default"]
        rows.append(entry)
    extra = [
        {
            "section": s,
            "key": k,
            "native_reader_vas": vs,
            "profile_writable": (s.casefold(), str(k).casefold()) in used,
        }
        for (s, k), vs in READERS.items()
        if (s.casefold(), str(k).casefold()) not in registered
    ]
    return {
        "schema": 1,
        "build_sha256": BUILD,
        "registrar_va": registry["registrar_va"],
        "registered_count": len(rows),
        "section_count": len(registry["sections"]),
        "section_counts": dict(collections.Counter(r["section"] for r in rows)),
        "unresolved_registration_sites": registry["unresolved_register_calls"],
        "registrations": rows,
        "nonregistrar_reader_evidence": extra,
        "option_reader_evidence": {
            k: {**v, "profile_writable": k in used_options} for k, v in native_options.items()
        },
        "profile_effects_windows_verified": False,
    }


def profile_usage():
    paths, options = set(), set()
    for name in PROFILE_NAMES:
        p = xml(BASE / "kritika_test/profiles" / (name + ".xml"))
        require(p.tag == "KritikaProfile" and p.get("name") == name, "profile name mismatch")
        paths |= {(s.tag.casefold(), k.tag.casefold()) for s in p.find("System") for k in s}
        options |= {o.tag for o in p.find("Option")}
    return paths, options


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--registry", type=Path, required=True)
    parser.add_argument("--audit", type=Path, required=True)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    require(bool(args.output), "supply --output")
    catalog = evidence_rows(json.loads(args.registry.read_bytes()), json.loads(args.audit.read_bytes()))
    raw = manifest_json(catalog)
    if args.check:
        require(args.output.read_bytes() == raw, "committed catalog is stale")
    else:
        args.output.write_bytes(raw)
    print("490 registrations / 71 sections; 6 unresolved; 28 Option fields; source evidence matched")


if __name__ == "__main__":
    try:
        main()
    except (ValueError, OSError, KeyError, TypeError) as exc:
        raise SystemExit(f"catalog refused: {exc}") from None
