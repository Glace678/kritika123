"""【模块职责】按真实 KD2 时间轴在目标像素尺寸直接画矢量观战镜头，通过标准 FFmpeg 导出静音 MP4。
【上下游】主动选定的本工程录像、输出尺寸、原时间范围；提供 1080p/4K、60 fps 演示片。
【不变量】无原版模型和声音时始终标为战术可视化，不拿放大截图、伪造配乐或演员片段充数。
【修改指南】固定两线程，帧时刻来自源频率；自动挑峰不等于有完整原版导演轨。
"""

import json
from fractions import Fraction
from math import cos, sin, pi
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
from .p18_replay_director import analyse, shot
from .p18_replay_reader import Replay, UNKNOWN, digest

COLORS = ("57E2C4", "FF9272", "8CB6FF", "FFCF65", "C9A1FF", "87D59B")
HEXAGON = tuple((cos(k * pi / 3), sin(k * pi / 3)) for k in range(6))
HEADER = """[Script Info]
ScriptType: v4.00+
PlayResX: {w}
PlayResY: {h}
ScaledBorderAndShadow: yes
[V4+ Styles]
Format: Name,Fontname,Fontsize,PrimaryColour,SecondaryColour,OutlineColour,BackColour,Bold,Italic,Underline,StrikeOut,ScaleX,ScaleY,Spacing,Angle,BorderStyle,Outline,Shadow,Alignment,MarginL,MarginR,MarginV,Encoding
Style: Main,DejaVu Sans,{font},&H00FFFFFF,&H00FFFFFF,&H00000000,&H00000000,0,0,0,0,100,100,0,0,1,0,0,7,0,0,0,1
[Events]
Format: Layer,Start,End,Style,Name,MarginL,MarginR,MarginV,Effect,Text
"""


def stamp(centiseconds):
    n = centiseconds
    return f"{n // 360000}:{n // 6000 % 60:02}:{n // 100 % 60:02}.{n % 100:02}"


def rgb(code):
    return code[4:6] + code[2:4] + code[:2]


def event(start, end, level, body):
    return f"Dialogue: {level},{start},{end},Main,,0,0,0,,{body}\n"


def polygon(points, col):
    coords = " ".join(f"{round(x)} {round(y)}" for x, y in points)
    xy = coords.split(" ", 2)
    return (
        "{\\an7\\pos(0,0)\\p1\\bord0\\shad0\\c&H"
        + rgb(col)
        + "&}m "
        + xy[0]
        + " "
        + xy[1]
        + " l "
        + xy[2]
        + "{\\p0}"
    )


def box(x, y, w, h, c):
    return polygon(((x, y), (x + w, y), (x + w, y + h), (x, y + h)), c)


def label(x, y, size, col, text):
    return (
        "{\\an7\\pos("
        + str(round(x))
        + ","
        + str(round(y))
        + ")\\fs"
        + str(round(size))
        + "\\c&H"
        + rgb(col)
        + "&}"
        + text
    )


def base(w, h, source, frames):
    start, end = stamp(0), stamp(frames * 100 // 60)
    out = []
    for k in range(1, 14):
        x = w * k / 14
        out.append(event(start, end, 0, box(x, h * 0.20, 2, h * 0.62, "283547")))
    for k in range(1, 9):
        y = h * (0.20 + 0.62 * k / 9)
        out.append(event(start, end, 0, box(w * 0.05, y, w * 0.90, 2, "263548")))
    out.append(event(start, end, 1, label(w * 0.05, h * 0.05, h * 0.036, "E7F4F1", "KRITIKA   /   MATCH FILM")))
    out.append(
        event(
            start,
            end,
            1,
            label(w * 0.05, h * 0.105, h * 0.018, "8FA7B9", "ANONYMOUS TELEMETRY   /   " + source.upper()),
        )
    )
    out.append(event(start, end, 1, box(w * 0.05, h * 0.86, w * 0.90, 3, "3D5268")))
    return out


def camera_basis(u):
    yaw = -0.28 + 0.56 * u
    return cos(yaw), sin(yaw)


def project(a, center, basis, w, h, scale):
    right, forward = basis
    x = (a[0] - center[0]) / 1000
    z = (a[2] - center[2]) / 1000
    # Elevation is relative to the observed focus, not the map origin. Unknown relief stays flat.
    height = 0 if UNKNOWN in (a[1], center[1]) else (a[1] - center[1]) / 1000
    dx = x * right - z * forward
    dz = x * forward + z * right
    return w * 0.5 + dx * scale, h * 0.53 + dz * scale * 0.58 - height * scale * 0.24


def track(i, row, xy, start, end, w, h, focus):
    x, y = xy
    radius = h * (0.025 if i == focus else 0.018)
    col = COLORS[i % len(COLORS)]
    pts = [(x + radius * side, y + radius * rise) for side, rise in HEXAGON]
    forms = [polygon(pts, col), label(x + radius * 1.4, y - radius, h * 0.018, "EBF6F5", str(i + 1))]
    if row[8] > 0:
        forms.append(label(x + radius, y - 3 * radius, h * 0.023, "FF775E", "-" + str(row[8])))
    return [event(start, end, 3, v) for v in forms]


def observed_focus(samples, selected):
    row = samples[selected]
    if row[0] != UNKNOWN and row[2] != UNKNOWN:
        return row[:3]
    for row in samples:
        if row[0] != UNKNOWN and row[2] != UNKNOWN:
            return row[:3]
    return None


def scene_commands(recording, start, focus_mark, seconds, width, height):
    total = round(seconds * 60)
    yield HEADER.format(w=width, h=height, font=round(height * 0.025))
    yield from base(width, height, recording.source, total)
    focus_tick = min(recording.frames - 1, max(0, focus_mark["tick"]))
    focused = focus_mark["track"]
    focus = observed_focus(recording.frame(focus_tick), focused)
    origin = Fraction(str(start)) * recording.rate
    first = 60 * origin.numerator
    step = recording.rate * origin.denominator
    denominator = 60 * origin.denominator
    for frame in range(total):
        # ASS uses centiseconds. The event must already be active when this 60 Hz frame arrives.
        begin, end = stamp(frame * 100 // 60), stamp((frame + 1) * 100 // 60)
        time = (frame + 0.5) / total
        blend = time**3 * (10 - 15 * time + 6 * time * time)
        basis = camera_basis(blend)
        tick = min(recording.frames - 1, (first + frame * step) // denominator)
        samples = recording.frame(tick)
        if focus is None:
            focus = observed_focus(samples, focused)
        for actor, sample in enumerate(samples):
            if sample[0] == UNKNOWN or sample[2] == UNKNOWN:
                continue
            point = project(sample, focus, basis, width, height, height * 0.105)
            yield from track(actor, sample, point, begin, end, width, height, focused)
        progress = box(width * 0.05, height * 0.86, width * 0.90 * (frame + 1) / total, height * 0.005, "57E2C4")
        yield event(begin, end, 4, progress)
        caption = f"SOURCE FRAME {tick:05}   /   {recording.rate} Hz"
        yield event(begin, end, 4, label(width * 0.05, height * 0.89, height * 0.021, "BDD5D7", caption))


def encode(stage, work, w, h, n):
    sink = shutil.which("ffmpeg")
    if not sink:
        raise ValueError("standard FFmpeg with libass and libx264 required")
    cmd = [
        sink,
        "-nostdin",
        "-v",
        "error",
        "-filter_threads",
        "1",
        "-f",
        "lavfi",
        "-i",
        f"color=c=0x111A28:s={w}x{h}:r=60",
        "-vf",
        "ass=scene.ass",
        "-frames:v",
        str(n),
        "-c:v",
        "libx264",
        "-threads",
        "2",
        "-preset",
        "ultrafast",
        "-crf",
        "22",
        "-pix_fmt",
        "yuv420p",
        "-an",
        "-movflags",
        "+faststart",
        str(stage),
    ]
    subprocess.run(cmd, cwd=work, capture_output=True, check=True, timeout=120)


def export(path, expected, target, height, seconds):
    dst = Path(target).absolute()
    if (
        height not in (1080, 2160)
        or not 0.25 <= seconds <= 30
        or dst.exists()
        or dst.suffix.lower() != ".mp4"
    ):
        raise ValueError("new 1080p/4K MP4 and 0.25–30 seconds required")
    w = height * 16 // 9
    with tempfile.TemporaryDirectory(dir=dst.parent) as folder:
        work = Path(folder)
        with Replay(path, expected) as recording:
            stats = analyse(recording)
            if recording.frames / recording.rate < seconds:
                raise ValueError("requested length exceeds observed recording")
            start, pick = shot(stats, recording.rate, recording.frames, seconds)
            source = recording.source
            # Keep only the current target frame's vector commands before the encoder starts.
            with (work / "scene.ass").open("w", encoding="utf-8") as script:
                script.writelines(scene_commands(recording, start, pick, seconds, w, height))
        stage = work / "film.mp4"
        encode(stage, work, w, height, round(seconds * 60))
        os.link(stage, dst)
    return {
        "sha256": digest(dst),
        "bytes": dst.stat().st_size,
        "width": w,
        "height": height,
        "fps": 60,
        "frames": round(seconds * 60),
        "source": source,
        "start_seconds": float(start),
        "focus": pick,
        "sound": "silent; no authorized source audio in this trace",
        "original_models": False,
    }
