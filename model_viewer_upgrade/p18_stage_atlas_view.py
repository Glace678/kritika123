# 【模块职责】仅在本机工坊显示原文扇区图和项目气象。
# 【上游入口与下游输出】登记的数值路由选择本地图册行，不接受路径。
# 【线程模型与不变量】每请求只读连接，没有发布或写命令。
# 【安全修改指南】使用工坊既有回环检查，禁止游戏跳转。
"""只读工坊：按数字行号浏览图纸和导出的 P14 城镇气象。没有上传、本地路径 URL、游戏操作。"""

import csv
import json
from math import isfinite
from pathlib import Path
from tools.common.p18_atlas_query import open_atlas, inventory, stages, stage, sector

BASE = "/zenith/stage-atlas/"
ROOT = Path(__file__).resolve().parent / "p18_stage_atlas"
ASSETS = {
    "": ("index.html", "text/html; charset=utf-8"),
    "room.js": ("room.js", "application/javascript"),
    "sky.js": ("sky.js", "application/javascript"),
    "style.css": ("style.css", "text/css"),
}
WEATHER = {"SUNNY", "OVERCAST", "RAIN", "STORM", "SNOW", "AURORA"}


def options(p):
    p.add_argument(
        "--p18-stage-atlas",
        nargs=2,
        metavar=("ATLAS", "ALMANAC"),
        help="绑定本机只读图册及 Java 导出的天气",
    )


def almanac(path):
    with Path(path).open() as f:
        if f.readline().rstrip() != "P18_TOWN_ALMANAC_V1":
            raise ValueError("不认识该城镇气象表")
        rows = [parse(r) for r in csv.reader(f, delimiter="\t")]
    if (
        not 96 <= len(rows) <= 3072
        or len(rows) % 96
        or any(b[0] - a[0] != 45000 for a, b in zip(rows, rows[1:]))
    ):
        raise ValueError("气象表须为连续的 1..32 游戏日")
    return rows


def parse(r):
    tick, hr, sun, weather, wet, red, green, blue = r
    h, deg, w, *rgb = map(float, [hr, sun, wet, red, green, blue])
    if not all(map(isfinite, [h, deg, w, *rgb])) or not (
        0 <= h < 24
        and -90 <= deg <= 90
        and weather in WEATHER
        and 0 <= w <= 1
        and all(0 <= a <= 1 for a in rgb)
    ):
        raise ValueError("气象样本超出值域")
    return [int(tick), h, deg, weather, w, *rgb]


def attach(app, config):
    if config:
        atlas, timeline = config
        with open_atlas(atlas) as db:
            totals = inventory(db)
        app.p18_stage_atlas = (Path(atlas), almanac(timeline), totals)


def reply(h, obj):
    h.reply(
        json.dumps(obj, ensure_ascii=False, allow_nan=False).encode(),
        "application/json",
    )


def data(cfg, rest):
    path, sky, totals = cfg
    if rest == "sky":
        return {"source": "P14 TownWeatherClockService", "rows": sky}
    if rest == "summary":
        return totals
    with open_atlas(path) as db:
        if rest == "stages":
            return {"rows": stages(db)}
        name, _, num = rest.partition("/")
        if (
            name not in ("stage", "sector")
            or not num.isascii()
            or not num.isdecimal()
            or len(num) > 8
        ):
            raise KeyError("无此图册视图")
        return (stage if name == "stage" else sector)(db, int(num))


def get(h):
    if not h.path.startswith(BASE):
        return False
    key = h.path[len(BASE) :]
    if key in ASSETS:
        file, mime = ASSETS[key]
        h.reply((ROOT / file).read_bytes(), mime)
    elif cfg := getattr(h.server, "p18_stage_atlas", None):
        try:
            reply(h, data(cfg, key))
        except KeyError:
            h.send_error(404, "atlas row not found")
    else:
        h.send_error(404, "local atlas not bound")
    return True
