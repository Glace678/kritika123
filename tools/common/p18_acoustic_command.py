"""【模块职责】提供明确的本机选材听音／声谱触觉导出命令及原表审计。
【上下游】受信本地动态库、机主选择的可读 WAV 或教学音色→新立体声 WAV 和同源 JSON。
【不变量】拒绝覆盖目标，不写游戏和硬件；成品分清自产试听与机主所选 PCM。
【修改指南】处理单个声源而非把整段混音分解；对原版声库无读取授权时保持未验。
"""

from pathlib import Path
import hashlib
import json
import os
import tempfile


def command(a):
    if a.operation == "stock":
        from .p18_acoustic_sources import audit

        return audit(a.archive, a.sha256)
    if a.operation == "rays":
        from .p18_job_pipeline import run

        return run(a)
    from .p18_acoustic_lab import Native, owned_mono, teaching, wav_bytes

    if bool(a.input) != bool(a.source_sha256):
        raise ValueError("input and independent source digest must be supplied together")
    if a.output.exists() or a.output.is_symlink() or a.output.suffix.lower() != ".wav":
        raise ValueError("new WAV destination required")
    meta = a.output.with_suffix(".acoustic.json")
    if meta.exists() or meta.is_symlink():
        raise ValueError("unique sidecar destination required")
    source = owned_mono(a.input, a.source_sha256) if a.input else teaching()
    dest = Native(a.library, a.library_sha256)
    stereo, facts = dest.render(source, a.scene, a.strength / 100)
    b = wav_bytes(stereo)
    facts["wav_sha256"] = hashlib.sha256(b).hexdigest()
    facts["source"] = "owner_selected_PCM" if a.input else "self_authored_tones"
    facts["input_sha256"] = a.source_sha256
    with tempfile.TemporaryDirectory(dir=a.output.parent) as d:
        audio = Path(d) / "audio"
        record = Path(d) / "meta"
        audio.write_bytes(b)
        record.write_text(json.dumps(facts, indent=2) + "\n")
        os.link(audio, a.output)
        try:
            os.link(record, meta)
        except OSError:
            if os.path.samefile(a.output, audio):
                a.output.unlink()
            raise
    return {
        "bytes": len(b),
        "sha256": facts["wav_sha256"],
        "frames": len(stereo),
        "haptic_updates": len(facts["haptics"]),
        "source": facts["source"],
    }


def register(commands):
    p = commands.add_parser("acoustics", help="本机自有声源的墙体、绕射、早反射与 10–300 Hz 触觉")
    s = p.add_subparsers(dest="operation", required=True)
    add_rays(s)
    q = s.add_parser("stock")
    q.add_argument("--archive", type=Path, required=True)
    q.add_argument("--sha256", required=True)
    r = s.add_parser("render")
    r.add_argument("--library", type=Path, required=True)
    r.add_argument("--library-sha256", required=True)
    r.add_argument("--input", type=Path)
    r.add_argument("--source-sha256")
    r.add_argument("--output", type=Path, required=True)
    cases = ("open", "stone", "wood", "metal", "water", "corner", "clear", "reflection", "above", "below")
    r.add_argument("--scene", choices=cases, required=True)
    r.add_argument("--strength", type=int, choices=range(101), default=0, metavar="0..100")
    q.set_defaults(run=command)
    r.set_defaults(run=command)


def add_rays(commands):
    r = commands.add_parser(
        "rays", help="把一帧普通声学线段送入真实两工 BVH 与双缓冲帧池"
    )
    r.add_argument("--library", required=True, type=Path)
    r.add_argument("--library-sha256", required=True)
    r.add_argument(
        "--scene", choices=("open", "stone", "wood", "metal", "water"), default="stone"
    )
    r.add_argument("--lanes", type=int, choices=(1, 2), default=2)
    r.add_argument(
        "--grain", type=int, choices=range(64, 257), metavar="64..256", default=64
    )
    r.add_argument("--owned-rays", nargs=2, metavar=("JSON", "SHA256"))
    r.add_argument("--output", type=Path)
    r.set_defaults(run=command)
