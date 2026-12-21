"""【模块职责】仅为选定且声纹文件摘要匹配的本机原声提供播放与既有口型时间轴预览。
【上下游】经批准的独立 pack、clip ID 与未改音频文件；固定同源 URL 输出这一个样本。
【不变量】不录音、不识别说话人、不取其他文件；未授权或未填文件则显示空状态。
【修改指南】嘴形是工程自有演示图，绝不能把原版动作表的社交命令当作嘴部骨骼。
"""

import hashlib
import json
import re
from pathlib import Path

BASE = "/zenith/visemes/"
ROOT = Path(__file__).resolve().parent / "p18_viseme_room"
ASSETS = {
    "": ("index.html", "text/html; charset=utf-8"),
    "player.js": ("player.js", "application/javascript"),
    "face.js": ("face.js", "application/javascript"),
    "style.css": ("style.css", "text/css; charset=utf-8"),
}


def options(p):
    p.add_argument(
        "--p18-viseme-preview", nargs=5, metavar=("PACK", "PACK_SHA", "CLIP_ID", "VOICE", "VOICE_SHA")
    )


def configure(option):
    if not option:
        return None
    from common.p18_viseme_codec import lookup

    pack, digest, key, voice, res = option
    index = Path(pack)
    recording = Path(voice)
    if index.is_symlink() or not index.is_file() or index.stat().st_size > 32 * 1024**2:
        raise ValueError("bounded cue index required")
    if hashlib.sha256(index.read_bytes()).hexdigest() != digest:
        raise ValueError("cue pack digest mismatch")
    clip = lookup(index, key)
    if recording.is_symlink() or not recording.is_file() or recording.stat().st_size > 24 * 1024**2:
        raise ValueError("ordinary finite recording required")
    raw = recording.read_bytes()
    if hashlib.sha256(raw).hexdigest() != res or res != clip["audio_sha256"]:
        raise ValueError("different voice for these cues")
    if raw[:4] == b"RIFF" and raw[8:12] == b"WAVE":
        mime = "audio/wav"
    elif raw[:4] == b"OggS":
        mime = "audio/ogg"
    else:
        raise ValueError("ordinary WAV or Ogg required")
    return json.dumps(clip, separators=(",", ":")).encode(), raw, mime


def audio_range(header, size):
    """Return the single inclusive byte range requested by the local media loader."""
    m = re.fullmatch(r"bytes=([0-9]{0,10})-([0-9]{0,10})", header)
    if not m or not any(m.groups()):
        return None
    a, b = m.groups()
    if a:
        start = int(a)
        stop = min(size - 1, int(b)) if b else size - 1
    else:
        start = max(0, size - int(b))
        stop = size - 1
    return (start, stop) if start <= stop else None


def send_audio(handler, audio, mime):
    headers = [("Accept-Ranges", "bytes")]
    header = handler.headers.get("Range")
    if not header:
        return handler.reply(audio, mime, extra_headers=headers)
    span = audio_range(header, len(audio))
    if span is None:
        headers.append(("Content-Range", f"bytes */{len(audio)}"))
        return handler.reply(b"", mime, status=416, extra_headers=headers)
    start, stop = span
    headers.append(("Content-Range", f"bytes {start}-{stop}/{len(audio)}"))
    return handler.reply(memoryview(audio)[start : stop + 1], mime, status=206, extra_headers=headers)


def get(handler):
    if not handler.path.startswith(BASE):
        return False
    key = handler.path[len(BASE) :]
    if key in ("cues", "voice"):
        value = getattr(handler.server, "p18_voice", None)
        if value is None:
            handler.reply(b"no local authorized audio selected", "text/plain", 404)
            return True
        cues, audio, mime = value
        if key == "cues":
            handler.reply(cues, "application/json")
        else:
            send_audio(handler, audio, mime)
        return True
    if key not in ASSETS:
        handler.send_error(404)
        return True
    file, mime = ASSETS[key]
    handler.reply((ROOT / file).read_bytes(), mime)
    return True
