# 【模块职责】将客户端 Database XML 编译为 StructuredBinaryStreamReader4 (SBF4) 二进制格式。
# 【上游入口与下游输出】读取原版明文 XML，输出到 fast_overlay_turbo/Database，保留窄串与旧式容器兼容。
# 【线程模型与不变量】进程池无共享可变状态；严禁把窄 std::string 字段误编为 UTF-16LE。
# 【安全修改指南（供人类与轻量 AI 阅读）】修改编码规则后必须在 Win11 验证进城镇位移与 LoadState 20/50 零崩溃。
#!/usr/bin/env python3
"""Lossless XML -> AllM StructuredBinary v4 (SBF4, magic 0x000fe126) compiler."""
from __future__ import annotations
import os, re, struct, xml.etree.ElementTree as ET
from pathlib import Path

SBF4_MAGIC = 0x000FE126

# Canonical container type fixes (matches JFZR.exe C++ expectedTypeName exactly)
CONTAINER_TYPE_MAP = {
    "Apple::Sdb::ActionInfo::State": "Apple::StaticDatabase::Action::State",
    "Appdle::Sdb::ActionInfo::State": "Apple::StaticDatabase::Action::State",
    "Apple::ActsionInfo::State": "Apple::StaticDatabase::Action::State",
    "Apple::Sdb::ActsionInfo::State": "Apple::StaticDatabase::Action::State",
    "Aspple::Sdb::ActionInfo::State": "Apple::StaticDatabase::Action::State",
    "Apple::Sdb::ActionInfo::Stand": "Apple::StaticDatabase::Action::State",
    "Apple::Sdb::Start": "Apple::StaticDatabase::Action::State",
    "Apple::Sd`b::ActionInfo": "Apple::Sdb::ActionInfo",
    "Apple::Sdb::3ActionInfo": "Apple::Sdb::ActionInfo",
    "Apple::Sdb::Actio nInfo": "Apple::Sdb::ActionInfo",
    "Apple::Sdb::ActionInfow": "Apple::Sdb::ActionInfo",
    "Apple::Sdb::ActsionInfo": "Apple::Sdb::ActionInfo",
    "AppleCN_banshee_Atk03a_d_PSdb::ActionInfo": "Apple::Sdb::ActionInfo",
    "Apple::Sdb::ActionkCommand": "Apple::Sdb::ActionCommand",
    "Apple::Sdbk::ActionCommand": "Apple::Sdb::ActionCommand",
    "Apple: db::ActionInfo::FadeEffectInfo": "Apple::Sdb::ActionInfo::FadeEffectInfo",
    "Apple:Sdb::ActionInfo::NpcFadeInfo": "Apple::Sdb::ActionInfo::FadeEffectInfo",
    "Apple::Sdb::Effectinfo": "Apple::Sdb::EffectInfo",
    "Apple::PlayerInfoState": "array",
    "ardray": "array",
    "array>": "array",
    "arrary": "array",
    "apair": "pair",
    "associtive_array": "associative_array",
    "assosiative_array": "associative_array",
    "associahtive_array": "associative_array",
    "associative_a11rray": "associative_array",
    "associative_ar": "associative_array",
    "associative_arhray": "associative_array",
    "associative_array>": "associative_array",
    "associatived_array": "associative_array",
    "associatsive_array": "associative_array",
}

FLOAT_TYPES = {"float", "falot", "fapdloat", "fl111oat"}
INT_TYPES = {"int", "Int", "int32", "long"}
UINT_TYPES = {"uint", "uint32", "ulong", "unsigned int", "unit32=", "usint32"}
SHORT_TYPES = {"short", "int16"}
USHORT_TYPES = {"ushort", "uint16"}
INT64_TYPES = {"int64", "__int64"}
UINT64_TYPES = {"uint64", "unsigned __int64"}
DOUBLE_TYPES = {"double"}
BOOL_TYPES = {"bool", "boolean", "IsFixedSudden"}
FLOAT4_TYPES = {"float4", "AllM::float4", "floatquat"}
UNTYPED_LEAF_MAP = {
    "CanBeCounterAttacked": "bool",
    "SyncEffect": "bool",
    "UseDefaultTimeType": "bool",
    "Id": "wstring",
}
# Exact C++ tag-type overrides for hand-edited Korean XML typos (verified by full 2,798-file audit)
ACTION_TAG_TYPE_FIX = {
    "FilePath": "wstring",
    "PositionType": "wstring",
    "DirectionType": "wstring",
    "ScaleType": "wstring",
    "PauseWhenFreeze": "bool",
    "StartActionId": "wstring",
    "AttackPowerRate": "uint32",
    "ExpectedHitCount": "int",
    "FixedZoom": "bool",
    "Interval": "float2",
}
VEC_RE = re.compile(r"^\s*\(\s*([^,]+)\s*,\s*([^,)]+)(?:\s*,\s*([^,)]+))?(?:\s*,\s*([^,)]+))?\s*\)\s*$")

_HASH_CACHE: dict[str, int] = {}

def sbf4_hash(s: str) -> int:
    h = _HASH_CACHE.get(s)
    if h is not None:
        return h
    acc = 0
    for ch in s:
        acc = (acc * 31 + (ord(ch) % 31)) % 0x3D09000
    _HASH_CACHE[s] = acc
    return acc

_STRIP_RE = re.compile(r"[\u202a-\u202e\ufeff\s]+")

def _parse_float(s: str) -> float:
    v = _STRIP_RE.sub("", s)
    if not v:
        return 0.0
    if v[-1] in ("f", "F") and len(v) > 1 and (v[-2].isdigit() or v[-2] == "."):
        v = v[:-1]
    return float(v)

def _parse_int(s: str) -> int:
    v = _STRIP_RE.sub("", s)
    if not v:
        return 0
    try:
        return int(v, 0)
    except ValueError:
        # Match C++ atoi/strtol truncating decimal literals like "2.5" -> 2
        if re.fullmatch(r"[+-]?\d+\.\d+[fF]?", v):
            return int(float(v.rstrip("fF")))
        raise

def encode_leaf(tp: str, val: str) -> bytes:
    t = tp.strip()
    vs = val.strip()
    if t in FLOAT_TYPES:
        if vs.startswith("("):
            m = VEC_RE.match(vs)
            if m and m.group(3) is None: return struct.pack("<ff", _parse_float(m.group(1)), _parse_float(m.group(2)))
            if m and m.group(4) is None: return struct.pack("<fff", _parse_float(m.group(1)), _parse_float(m.group(2)), _parse_float(m.group(3)))
        return struct.pack("<f", _parse_float(vs))
    if t in INT_TYPES:
        return struct.pack("<i", _parse_int(val))
    if t in UINT_TYPES:
        return struct.pack("<I", _parse_int(val) & 0xFFFFFFFF)
    if t in BOOL_TYPES:
        b = 1 if val.strip().lower() in ("true", "1") else 0
        return struct.pack("<B", b)
    if t in DOUBLE_TYPES:
        return struct.pack("<d", _parse_float(val))
    if t in INT64_TYPES:
        return struct.pack("<q", _parse_int(val))
    if t in UINT64_TYPES:
        return struct.pack("<Q", _parse_int(val) & 0xFFFFFFFFFFFFFFFF)
    if t in SHORT_TYPES:
        return struct.pack("<h", _parse_int(val))
    if t in USHORT_TYPES:
        return struct.pack("<H", _parse_int(val) & 0xFFFF)
    if t in ("float2", "float3", "int2") or t in FLOAT4_TYPES:
        m = VEC_RE.match(val)
        if not m:
            raise ValueError(f"Bad vector {t}={val!r}")
        if t == "float2": return struct.pack("<ff", _parse_float(m.group(1)), _parse_float(m.group(2)))
        if t == "float3": return struct.pack("<fff", _parse_float(m.group(1)), _parse_float(m.group(2)), _parse_float(m.group(3)))
        if t in FLOAT4_TYPES: return struct.pack("<ffff", _parse_float(m.group(1)), _parse_float(m.group(2)), _parse_float(m.group(3)), _parse_float(m.group(4)))
        if t == "int2": return struct.pack("<ii", _parse_int(m.group(1)), _parse_int(m.group(2)))
    if t == "string":
        b = val.encode("utf-8") + b"\x00"
        return struct.pack("<I", len(b)) + b
    # Default: wstring / resource / locale / enums -> u32 byteLen + UTF-16LE + NUL
    b = val.encode("utf-16-le") + b"\x00\x00"
    return struct.pack("<I", len(b)) + b


class _Node:
    __slots__ = ("keys", "key_map", "children")
    def __init__(self) -> None:
        self.keys: list[list] = []      # [nameHash, offsets_list, child_idx_list]
        self.key_map: dict[int, int] = {}
        self.children: list[_Node] = []

    def add_occ(self, name_hash: int, offset: int, child_idx: int) -> None:
        idx = self.key_map.get(name_hash)
        if idx is None:
            self.key_map[name_hash] = len(self.keys)
            self.keys.append([name_hash, [offset], [child_idx]])
        else:
            rec = self.keys[idx]
            rec[1].append(offset)
            rec[2].append(child_idx)

def _parse_ver(s: str | None) -> tuple[int, int]:
    if not s:
        return (0, 0)
    m = VEC_RE.match(s)
    return (int(m.group(1)), int(m.group(2))) if m else (0, 0)

# Exact C++ narrow std::string fields verified from JFZR.exe FUN_0042ae30 (+0x28)
NARROW_STRING_FIELDS = {
    ("Apple::StaticDatabase::Action::State", "Id"),
    ("Apple::Sdb::Buff", "StateId"),
    ("EventSystem::OnGmEventInfo", "GmEventType"),
    ("ShaderParams", "Name"),
    ("AllM::Net::Address", "Ip"),
    ("Apple::Client::Audio::FmodEvent", "Name"),
    ("Apple::Client::Audio::FmodGroup", "Name"),
    ("Apple::Client::Audio::FmodCategory", "Name"),
    ("Apple::Client::Audio::FmodReverb", "Name"),
    ("Apple::Client::Audio::FmodMusicCue", "Name"),
    ("Apple::Client::Audio::FmodMusicParameter", "Name"),
}

def _serialize_node(
    elem: ET.Element,
    node: _Node,
    data: bytearray,
    is_action: bool = False,
    in_params: bool = False,
    parent_type: str = "",
) -> None:
    parent_tag = elem.tag
    for child in elem:
        nh = sbf4_hash(child.tag)
        off = len(data)
        val = child.attrib.get("value")
        tp = child.attrib.get("type", "").strip()
        if val is None and len(child) == 0 and is_action and child.tag == "AnimationPath":
            val = ""
            tp = "wstring"
        # Legacy <MeshPaths><item type="resource" value="..."/> is deserialized as an empty MeshPathData container
        is_legacy_meshpath = (parent_tag == "MeshPaths" and child.tag == "item" and val is not None and len(child) == 0)
        if val is not None and len(child) == 0 and not is_legacy_meshpath:
            if in_params and child.tag in ("key", "value"):
                tp = "string"
            elif (parent_type, child.tag) in NARROW_STRING_FIELDS:
                tp = "string"
            elif is_action and child.tag in ACTION_TAG_TYPE_FIX:
                tp = ACTION_TAG_TYPE_FIX[child.tag]
            if not tp:
                tp = UNTYPED_LEAF_MAP.get(child.tag, "")
                if not tp:
                    raise ValueError(f"Untyped leaf tag <{child.tag} value={val!r}/>")
            if tp in BOOL_TYPES and ("/" in val or "\\" in val or "." in val):
                tp = "wstring"
            node.add_occ(nh, off, len(node.children))
            data.extend(encode_leaf(tp, val))
        else:
            cidx = len(node.children)
            node.add_occ(nh, off, cidx)
            cnode = _Node()
            node.children.append(cnode)
            if not tp:
                if child.tag in ("OverrideAnimationPathByClassList", "DecorationObjects"):
                    tp = "array"
                elif child.tag == "item" and parent_tag == "OverrideAnimationPathByClassList":
                    tp = "Apple::Sdb::ActionInfo::OverrideAnimationPathByClass"
            canon_tp = CONTAINER_TYPE_MAP.get(tp, tp)
            maj, mino = _parse_ver(child.attrib.get("version"))
            data.extend(struct.pack("<III", sbf4_hash(canon_tp), maj, mino))
            next_in_params = in_params or (child.tag == "Params" and parent_type in (
                "Apple::StaticDatabase::Action::State",
                "Apple::Sdb::Buff",
            ))
            _serialize_node(child, cnode, data, is_action, next_in_params, canon_tp)

def _write_index(node: _Node, out: bytearray) -> None:
    out.extend(struct.pack("<I", len(node.keys)))
    for nh, offs, cidxs in node.keys:
        n = len(offs)
        out.extend(struct.pack(f"<III{n}I{n}I", nh, n, n, *offs, *cidxs))
    out.extend(struct.pack("<I", len(node.children)))
    for ch in node.children:
        _write_index(ch, out)

def compile_xml_bytes(raw: bytes, is_action: bool = False) -> bytes:
    if raw[:2] in (b"\xff\xfe", b"\xfe\xff"):
        text = raw.decode("utf-16")
    elif raw[:3] == b"\xef\xbb\xbf":
        text = raw[3:].decode("utf-8")
    else:
        text = raw.decode("utf-8")
    # Strip XML declaration so ET parses cleanly even when encoding="utf-16" is declared in UTF-8 text
    text = re.sub(r"^\s*<\?xml\b[^?]*\?>", "", text, count=1)
    root = ET.fromstring(text)
    data = bytearray(8)  # reserve 8-byte header
    root_node = _Node()
    _serialize_node(root, root_node, data, is_action=is_action)
    idx_off = len(data)
    struct.pack_into("<II", data, 0, SBF4_MAGIC, idx_off)
    _write_index(root_node, data)
    return bytes(data)

def compile_file(src: Path, dst: Path) -> tuple[int, int]:
    """Compile first, then replace a distinct destination atomically."""
    import tempfile
    if src.resolve() == dst.resolve() or (dst.exists() and src.samefile(dst)):
        raise ValueError("source and output must be distinct")
    raw = src.read_bytes()
    out = compile_xml_bytes(raw, is_action="action" in {p.casefold() for p in src.resolve().parts})
    dst.parent.mkdir(parents=True, exist_ok=True)
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(dir=dst.parent, prefix=".sbf4-", delete=False) as handle:
            temporary = Path(handle.name)
            handle.write(out)
        os.replace(temporary, dst)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)
    return len(raw), len(out)


# The three retail reader failures have no matching loose XML in this project.
# Automatic overlays must keep the pinned Win11 plain-XML behaviour until verified.
KEEP_XML = {
    "dblist.xml", "dropruleinfos.xml", "actionlist.xml", "actioncommandlist.xml", "overridecommandlist.xml",
    "class/warrior.xml", "npclist/99_testnpc/testnpc.xml", "stage/pop/pop_advent_st03.xml",
}


def batch_inputs(source: Path, destination: Path):
    source, destination = source.resolve(), destination.resolve()
    if not source.is_dir():
        raise ValueError(f"source database directory not found: {source}")
    if source == destination or source in destination.parents or destination in source.parents:
        raise ValueError("source and output directories must be disjoint")
    result = []
    for path in sorted(source.rglob("*")):
        if not path.is_file() or path.suffix.casefold() != ".xml":
            continue
        relative = path.relative_to(source)
        output = destination / relative
        if relative.as_posix().casefold() in KEEP_XML:
            if output.exists():
                raise ValueError(f"plain XML must remain active; move the previous override: {relative}")
            continue
        if relative.parts[0].casefold() == "action" or path.stat().st_size >= 32768:
            result.append((path, output))
    return result


def compile_job(paths):
    src, dst = paths
    try:
        size, compiled = compile_file(src, dst)
        return size, compiled, None
    except (OSError, ValueError, OverflowError, struct.error, ET.ParseError) as error:
        return 0, 0, f"{src}: {error}"


def run_batch(source: Path, destination: Path, workers: int) -> int:
    from concurrent.futures import ProcessPoolExecutor
    import sys
    inputs = batch_inputs(source, destination)
    ok = failed = raw_bytes = compiled_bytes = 0
    with ProcessPoolExecutor(max_workers=workers) as pool:
        for source_size, result_size, error in pool.map(compile_job, inputs, chunksize=8):
            if error:
                print(error, file=sys.stderr)
                failed += 1
                continue
            ok += 1
            raw_bytes += source_size
            compiled_bytes += result_size
    print(f"Batch SBF4: ok={ok}, errors={failed}, {raw_bytes} -> {compiled_bytes} bytes")
    return int(failed != 0)


def main() -> int:
    import argparse
    import sys
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--batch", action="store_true")
    parser.add_argument("--jobs", type=int, choices=(1, 2), default=2)
    parser.add_argument("source", nargs="?", type=Path)
    parser.add_argument("destination", nargs="?", type=Path)
    args = parser.parse_args()
    if bool(args.source) != bool(args.destination):
        parser.error("supply both source and destination")
    game = Path(__file__).resolve().parents[2]
    try:
        if args.batch:
            source = args.source or game / "Resource/Common/Database"
            dest = args.destination or game / "kritika_test/fast_overlay_turbo/Database"
            return run_batch(source, dest, args.jobs)
        if args.source is None:
            parser.error("supply source and destination XML paths")
        source_size, result_size = compile_file(args.source, args.destination)
    except (OSError, ValueError, OverflowError, struct.error, ET.ParseError) as error:
        print(error, file=sys.stderr)
        return 1
    print(f"Compiled {args.source.name}: {source_size:,} -> {result_size:,} bytes")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
