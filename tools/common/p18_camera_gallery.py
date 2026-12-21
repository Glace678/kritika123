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
    if code == 1 and len(coords) != 192:
        raise ValueError("64字幕布局不完整")
    return {
        "code": code,
        "ns": ns,
        "quads": quads,
        "labels": [coords[i : i + 3] for i in range(0, len(coords), 3)],
    }


def parse(text):
    lines = iter(text.splitlines())
    if next(lines, None) != "P18_CAMERA_GALLERY_V1":
        raise ValueError("不是自建摄影输出")
    rooms = []
    for line in lines:
        tag, *r = line.split()
        if tag == "R":
            rooms.append({"id": int(r[0]), "boxes": [], "frames": []})
        elif tag == "B":
            rooms[-1]["boxes"].append(numbers(r))
        elif tag == "F":
            rooms[-1]["frames"].append(pose(r))
        elif tag == "H":
            rooms[-1]["frames"][-1]["hud"] = hud(r)
        else:
            raise ValueError("未知展厅记录")
    if [r["id"] for r in rooms] != [0, 1] or any(
        len(r["frames"]) != 144 for r in rooms
    ):
        raise ValueError("两组展品的取景序列不完整")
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
    template = (ASSETS / "index.html").read_text()
    replacements = {
        "P18_GALLERY_DATA": data,
        "P18_GALLERY_SCRIPT": (ASSETS / "gallery.js").read_text(),
        "P18_GALLERY_STYLE": (ASSETS / "style.css").read_text(),
    }
    for token, content in replacements.items():
        if template.count(token) != 1:
            raise ValueError("模板占位数量不符")
        template = template.replace(token, content, 1)
    with new_stage(a.output) as d:
        (d / "index.html").write_text(template)
        (d / "gallery.json").write_text(data)
    return {
        "rooms": len(rows),
        "samples": sum(len(r["frames"]) for r in rows),
        "commercial_assets": 0,
        "bytes": len(template.encode()),
    }


def studio_still(args):
    """Export one real calibration PNG; do not confuse it with the three-grid QA trial."""
    directory = args.directory.resolve()
    directory.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
    target = directory / ("studio-" + stamp + ".png")
    workshop = ASSETS.parent / "p9_workshop.py"
    process = subprocess.run([sys.executable, "-B", str(workshop), "--photo8k", str(target),
                              "--photo-calibration"], capture_output=True, text=True, cwd=ASSETS.parents[1])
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
