"""【模块职责】依据合法明文原表登记与显式音频清单，离线生成独立口型图包。
【上下游】小资源包、两份独立摘要和不超过 24,000 条有权声音；输出只包含口型与指纹。
【不变量】不解包游戏语音容器，不改源音，不从社交动作名推断口型，也不把录音发往网络。
【修改指南】需要真实骨骼、声轨或带时间戳的音素才能扩展原版接线；独立样例不可计成原版全库。
"""

import hashlib
import json
from pathlib import Path
from xml.etree import ElementTree as ET
from .p18_npc_sources import source_bytes, payload
from .p18_quest_item_sources import PREFIX, members
from .p18_shaders import new_stage

REG = "/Database/DBList.xml"
EXP = "/Database/ActionExpressionInfo.xml"
AUDIO = {".wav", ".ogg", ".flac", ".mp3", ".m4a", ".wem"}


def sha(data):
    return hashlib.sha256(data).hexdigest()


def native(archive, expected):
    raw = source_bytes(archive, expected)
    found = {}
    count = 0
    total = 0
    with members(raw) as src:
        for item in src:
            total += max(512, item.size + 512)
            if total > 1024**3:
                raise ValueError("small archive expansion exceeds limit")
            if not item.isfile():
                continue
            if Path(item.name).suffix.lower() in AUDIO:
                count += 1
            if item.name not in (PREFIX + REG, PREFIX + EXP):
                continue
            if item.name in found:
                raise ValueError("ambiguous original expression source")
            found[item.name] = payload(src, item)
    db = ET.fromstring(found[PREFIX + REG])
    source = found[PREFIX + EXP]
    links = db.findall("./DatabaseList/ActionExpressionInfoPath")
    if len(links) != 1 or links[0].get("type") != "resource" or links[0].get("value") != EXP:
        raise ValueError("no unique registered original expression table")
    root = ET.fromstring(source)
    rows = []
    for row in root.findall("./ActionExpressionInfo/Actions/item"):
        vals = {k: row.find(k).attrib["value"] for k in ("Index", "Name", "ActionId")}
        rows.append(vals)
    return {
        "table": EXP,
        "table_sha256": sha(source),
        "table_bytes": len(source),
        "registry_sha256": sha(found[PREFIX + REG]),
        "native_rows": rows,
        "native_fields": sorted({x.tag for x in root.iter()}),
        "loose_audio_named_in_this_archive": count,
        "native_viseme_slot_mapping": None,
    }


def document(path, digest):
    if path.is_symlink() or not path.is_file() or path.stat().st_size > 24 * 1024**2:
        raise ValueError("bounded local voice manifest required")
    data = path.read_bytes()
    if sha(data) != digest:
        raise ValueError("explicit voice-list SHA-256 mismatch")
    obj = json.loads(data)
    if obj.get("schema") != "p18-authorized-voices-1" or not isinstance(obj.get("clips"), list):
        raise ValueError("expected a selected ordinary-voice manifest")
    return obj["clips"]


def ordinary(root, rel, expected):
    p = Path(rel)
    if p.is_absolute() or not p.parts or any(v in ("", ".", "..") for v in p.parts):
        raise ValueError("relative recording filename required")
    path = root / p
    if path.resolve() != path or not path.is_file() or path.stat().st_size > 24 * 1024**2:
        raise ValueError("unexpected ordinary recording source")
    raw = path.read_bytes()
    if sha(raw) != expected:
        raise ValueError("source recording differs from independent manifest")
    return raw


def bake(args):
    from . import p18_voice_features as voice
    from . import p18_viseme_codec as codec

    info = native(args.archive, args.expect_archive_sha256)
    rows = document(args.manifest, args.expect_manifest_sha256)
    root = args.manifest.resolve().parent
    with new_stage(args.output) as stage:
        result = write_pack(stage / "lips.vsync", rows, info, root, voice, codec)
        (stage / "measurements.json").write_text(
            json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf8"
        )
    return result


def write_pack(path, rows, info, root, voice, codec):
    seen = set()
    details = []
    totals = dict.fromkeys(voice.SHAPES, 0)
    total_samples = 0
    total_cues = 0
    overall = hashlib.sha256()
    with path.open("xb") as out:
        out.write(codec.header(len(rows), info["table_sha256"]))
        for item in rows:
            q, chunk = one(item, root, voice, codec, seen)
            out.write(chunk)
            total_samples += q["samples_16k"]
            total_cues += q["runs"]
            overall.update(bytes.fromhex(q["sha256"]))
            for key, v in q["acoustic_shape_frames"].items():
                totals[key] += v
            if len(details) < 128:
                details.append(q)
    return {
        "clips": len(rows),
        "audio_samples_16k": total_samples,
        "total_runs": total_cues,
        "shape_slots": list(voice.SHAPES),
        "index_bytes": path.stat().st_size,
        "index_sha256": sha(path.read_bytes()),
        "source_hash_chain": overall.hexdigest(),
        "native_expression": info,
        "acoustic_frames_by_shape": totals,
        "clip_details": details,
        "details_omitted": len(rows) - len(details),
        "original_game_audio_verified": 0,
        "source_files_modified": False,
        "in_original_game": False,
        "time_quantum_ms": 10,
    }


def one(item, root, voice, codec, seen):
    key = item["id"]
    expected = item["sha256"]
    hints = item.get("phones", [])
    if not isinstance(key, str) or not codec.KEY.fullmatch(key) or key in seen:
        raise ValueError("invalid or repeated clip identifier")
    if not isinstance(hints, list) or len(hints) > 18000:
        raise ValueError("too many phone intervals for one voice")
    seen.add(key)
    raw = ordinary(root, item["file"], expected)
    pcm = voice.decode(raw)
    labels, conf, result = voice.acoustic(pcm)
    overrides = codec.align(labels, conf, hints, len(pcm))
    runs = codec.event_runs(labels, conf)
    chunk = codec.encode(key, expected, len(pcm), runs)
    result.update(
        id=key,
        sha256=expected,
        source_bytes=len(raw),
        samples_16k=len(pcm),
        runs=len(runs),
        provided_alignment_frames=overrides,
        first_tick=0,
        last_run_tick=runs[-1][0],
    )
    return result, chunk


def register(sub):
    p = sub.add_parser("bake-visemes", help="为已明确选定的普通录音烘焙12槽口型时间轴；绝不改原声")
    for key in ("archive", "manifest", "output"):
        p.add_argument("--" + key, type=Path, required=True)
    for key in ("expect-archive-sha256", "expect-manifest-sha256"):
        p.add_argument("--" + key, required=True)
    p.set_defaults(run=bake)
