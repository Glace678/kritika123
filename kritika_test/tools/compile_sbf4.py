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

def _compile_one(args: tuple[str, str]) -> tuple[str, int, int, str]:
    src_s, dst_s = args
    src, dst = Path(src_s), Path(dst_s)
    is_action = "\\action\\" in src_s.lower() or "/action/" in src_s.lower()
    try:
        out = compile_xml_bytes(src.read_bytes(), is_action=is_action)
        dst.parent.mkdir(parents=True, exist_ok=True)
        dst.write_bytes(out)
        return (src.name, src.stat().st_size, len(out), "")
    except Exception as ex:
        return (src.name, 0, 0, str(ex))

if __name__ == "__main__":
    import concurrent.futures, sys, time
    if len(sys.argv) >= 2 and sys.argv[1] == "--batch":
        t0 = time.perf_counter()
        res_db = Path(r"e:\疾风之刃\Resource\Common\Database")
        out_db = Path(r"e:\疾风之刃\kritika_test\fast_overlay_turbo\Database")
        skip_rel = {
            "dblist.xml", "dropruleinfos.xml", "actionlist.xml",
            "actioncommandlist.xml", "overridecommandlist.xml",
        }
        jobs: list[tuple[str, str]] = []
        # 1) All Action/*.xml
        for p in sorted((res_db / "Action").rglob("*.xml")):
            rel = p.relative_to(res_db)
            jobs.append((str(p), str(out_db / rel)))
        # 2) All non-Action XMLs >= 32 KB raw (covers Item, Projectile, NpcList, Stage, Quest, Buff, root)
        others = sorted(
            [p for p in res_db.rglob("*.xml")
             if p.relative_to(res_db).parts[0].lower() != "action"
             and p.relative_to(res_db).as_posix().lower() not in skip_rel
             and p.stat().st_size >= 32768],
            key=lambda p: -p.stat().st_size,
        )
        for p in others:
            rel = p.relative_to(res_db)
            jobs.append((str(p), str(out_db / rel)))
        ok = skip = in_b = out_b = 0
        errs: list[str] = []
        with concurrent.futures.ProcessPoolExecutor(max_workers=min(12, os.cpu_count() or 4)) as ex:
            for name, ib, ob, err in ex.map(_compile_one, jobs, chunksize=16):
                if err:
                    skip += 1
                    if len(errs) < 12: errs.append(f"{name}: {err}")
                else:
                    ok += 1; in_b += ib; out_b += ob
        dt = time.perf_counter() - t0
        print(f"Batch SBF4 done in {dt:.2f}s: ok={ok}, kept_xml={skip}, {in_b/1e6:.1f} MB -> {out_b/1e6:.1f} MB")
        for e in errs: print("  kept_xml:", e)
    else:
        src, dst = Path(sys.argv[1]), Path(sys.argv[2])
        out = compile_xml_bytes(src.read_bytes())
        dst.parent.mkdir(parents=True, exist_ok=True)
        dst.write_bytes(out)
        print(f"Compiled {src.name}: {src.stat().st_size:,} -> {len(out):,} bytes (magic={out[:4].hex()})")
