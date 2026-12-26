"""【模块职责】把指定版本原生摄影导出的静态结果变成可直接打开的交互展厅。
【上游入口与下游输出】自建 C++ 展厅程序输入，两组几何、镜位、字幕和 HTML 输出。
【线程模型与不变量】仅运行 SHA-256 与操作员选择一致的程序；页面独立无任何网络请求。
【安全修改指南】失败的取景保持失败，影视构图不作原游戏通行、性能或权限证据。
"""

from datetime import datetime, timezone
import hashlib
import json
from math import isfinite
from pathlib import Path
import re
import subprocess
import sys
from .p18_shaders import new_stage

ASSETS = Path(__file__).resolve().parents[2] / "model_viewer_upgrade/p18_camera_gallery"


def numbers(raw):
    values = list(map(float, raw))
    if not all(map(isfinite, values)):
        raise ValueError("镜头数值非有限")
    return values


def pose(raw):
    index, status = map(int, raw[:2])
    f = {"i": index, "status": status}
    if status != 1:
        if len(raw) != 2:
            raise ValueError("失败取景不能附带成功姿态")
        return f
    v = numbers(raw[2:])
    if len(v) != 41:
        raise ValueError("镜头与16束返回数量不符")
    return {
        **f,
        "eye": v[:3],
        "pivot": v[3:6],
        "forward": v[6:9],
        "p": v[9:11],
        "s": v[11:13],
        "world_p": v[13:16],
        "world_s": v[16:19],
        "fov": v[19],
        "arm": v[20],
        "wanted": v[21],
        "flags": int(v[22]),
        "casts": int(v[23]),
        "tests": int(v[24]),
        "whiskers": v[25:],
    }


def hud(raw):
    code, ns, quads = map(int, raw[:3])
    coords = numbers(raw[3:])
    if ns < 0 or (code != 1 and coords):
        raise ValueError("字幕时间或失败记录不合法")
    if code == 1 and len(coords) != 192:
        raise ValueError("64字幕布局不完整")
    return {
        "code": code,
        "ns": ns,
        "quads": quads,
        "labels": [coords[i : i + 3] for i in range(0, len(coords), 3)],
    }


def add_gallery_record(room, tag, raw):
    frames = room["frames"]
    if tag == "F":
        frame = pose(raw)
        if frame["i"] != len(frames) or frame["i"] >= 144:
            raise ValueError("展厅帧号必须按房间从 0 连续递增")
        frames.append(frame)
        return
    if tag == "H":
        if not frames or frames[-1]["status"] != 1 or "hud" in frames[-1]:
            raise ValueError("字幕记录没有对应的成功取景，或该帧已有字幕")
        frames[-1]["hud"] = hud(raw)
        return
    if tag == "B" and not frames:
        box = numbers(raw)
        if len(box) != 6:
            raise ValueError("展厅盒体必须有六个坐标")
        room["boxes"].append(box)
        return
    raise ValueError("未知或顺序错误的展厅记录")


def complete_room(room):
    frames = room["frames"]
    if len(frames) != 144:
        return False
    return all(frame["status"] != 1 or "hud" in frame for frame in frames)


def parse(text):
    lines = iter(text.splitlines())
    if next(lines, None) != "P18_CAMERA_GALLERY_V1":
        raise ValueError("不是自建摄影输出")
    rooms = []
    for line in lines:
        tag, *raw = line.split()
        if tag == "R":
            if len(raw) != 1 or len(rooms) >= 2 or int(raw[0]) != len(rooms):
                raise ValueError("展厅房间编号或顺序不符")
            rooms.append({"id": len(rooms), "boxes": [], "frames": []})
        elif rooms:
            add_gallery_record(rooms[-1], tag, raw)
        else:
            raise ValueError("展厅记录出现在第一个房间之前")
    if len(rooms) != 2 or not all(map(complete_room, rooms)):
        raise ValueError("两组展品的取景或字幕序列不完整")
    return rooms


def gather(a):
    path = a.program.resolve(strict=True)
    if path.name not in (
        "p18-camera-gallery",
        "p18-camera-gallery.exe",
    ) or not re.fullmatch(r"[a-f0-9]{64}", a.program_sha):
        raise ValueError("请传入本项目摄影导出及独立摘要")
    if hashlib.sha256(path.read_bytes()).hexdigest() != a.program_sha:
        raise ValueError("摄影导出程序摘要不同")
    r = subprocess.run([str(path)], capture_output=True, text=True, timeout=6)
    if r.returncode or len(r.stdout) > 5 * 1024 * 1024:
        raise ValueError("摄影导出失败或大小不符")
    return parse(r.stdout)


def run(a):
    rows = gather(a)
    data = json.dumps(rows, separators=(",", ":"), ensure_ascii=True, allow_nan=False)
    template = (ASSETS / "index.html").read_text(encoding="utf-8")
    replacements = {
        "P18_GALLERY_DATA": data,
        "P18_GALLERY_SCRIPT": (ASSETS / "gallery.js").read_text(encoding="utf-8"),
        "P18_GALLERY_STYLE": (ASSETS / "style.css").read_text(encoding="utf-8"),
    }
    for token, content in replacements.items():
        if template.count(token) != 1:
            raise ValueError("模板占位数量不符")
        template = template.replace(token, content, 1)
    page = template.encode("utf-8")
    with new_stage(a.output) as d:
        (d / "index.html").write_bytes(page)
        (d / "gallery.json").write_bytes(data.encode("utf-8"))
    return {
        "rooms": len(rows),
        "samples": sum(len(r["frames"]) for r in rows),
        "commercial_assets": 0,
        "bytes": len(page),
    }


def studio_still(args):
    """Export one real calibration PNG; do not confuse it with the three-grid QA trial."""
    directory = args.directory.resolve()
    directory.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
    target = directory / ("studio-" + stamp + ".png")
    process = subprocess.run(
        [sys.executable, "-B", "-m", "zenith.optics.tiled_photo", str(target)],
        capture_output=True, text=True, cwd=ASSETS.parents[1],
    )
    if process.returncode:
        detail = process.stderr.strip().splitlines()
        raise ValueError(detail[-1] if detail else "8K 样片导出失败")
    result = json.loads(process.stdout)
    return {**result, "output": str(target), "bytes": target.stat().st_size}


def command(c):
    p = c.add_parser(
        "camera-gallery", help="生成无联网的可互动双焦点摄影展厅，只用自建几何"
    )
    p.add_argument("--program", required=True, type=Path)
    p.add_argument("--program-sha", required=True)
    p.add_argument("--output", type=Path, required=True)
    p.set_defaults(run=run)
    still = c.add_parser("studio-still", help="导出一张独立 8K 校准样片，不启动游戏或覆盖旧照片")
    still.add_argument("--directory", type=Path, required=True)
    still.set_defaults(run=studio_still)
