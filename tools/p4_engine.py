"""Read-only evidence readers shared by the Phase 4 tools (standard library)."""

import hashlib
import json
import os
import re
import stat
import xml.etree.ElementTree as ET
from pathlib import Path

BASE = Path(__file__).resolve().parents[1]
BUILD = "89c09408c06ae749b5a3cfa353d476869e3c870f6c71744cdabab2e5ad5b2cd9"
PROFILE_NAMES = ("balanced-144hz", "ultra-144hz", "low-latency-physx")
MIB = 1 << 20


def require(condition, message):
    if not condition:
        raise ValueError(message)


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def manifest_json(value):
    return (json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True) + "\n").encode()


def no_links(path):
    """Refuse symlinks / NTFS reparse points in all existing ancestors."""
    path = Path(os.path.abspath(path))
    for p in (*reversed(path.parents), path):
        try:
            attrs = p.lstat()
        except FileNotFoundError:
            continue
        require(not stat.S_ISLNK(attrs.st_mode) and
                not (getattr(attrs, "st_file_attributes", 0) & 0x400),
                f"link/reparse point refused: {p.name}")
    return path


def xml_text(path, maximum=4 * MIB):
    path = no_links(path)
    require(path.is_file() and path.stat().st_size <= maximum,
            f"missing or oversized XML: {path.name}")
    raw = path.read_bytes()
    require(not raw.startswith(b"\xfe\xff"), f"unexpected UTF-16BE: {path.name}")
    if raw.startswith(b"\xff\xfe"):
        bom, encoding = b"\xff\xfe", "utf-16le"
    elif raw.startswith(b"\xef\xbb\xbf"):
        bom, encoding = b"\xef\xbb\xbf", "utf-8"
    else:
        bom, encoding = b"", "utf-8"
    text = raw[len(bom):].decode(encoding)
    require(not re.search(r"<!\s*(?:DOCTYPE|ENTITY)\b", text, re.I),
            f"DTD/entity rejected: {path.name}")
    return text, encoding, bom


def xml(path):
    return ET.fromstring(xml_text(path)[0])


def signed_pe(path):
    """Only the owner-supplied reference PE is accepted, and never executed."""
    require(digest(path) == BUILD, "wrong PE hash")
    with path.open("rb") as f:
        f.seek(0x3c)
        offset = int.from_bytes(f.read(4), "little")
        f.seek(offset)
        header = f.read(26)
    require(header[:4] == b"PE\x00\x00" and header[4:6] == b"\x4c\x01"
            and header[24:26] == b"\x0b\x01", "expected PE32/x86 reference")
    return {"machine": "x86", "large_address_aware": bool(header[22] & 0x20), "sha256": BUILD}


def source_only(root, rel):
    path = no_links(root / rel)
    require(path.is_file(), f"source missing: {rel}")
    return path
