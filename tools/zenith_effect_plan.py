# 【模块职责】从同图真实实例推断火盆或灯具的安装高度，从共享水格边提取陡降候选。
# 【上游入口与下游输出】预热工具将 SB4 模型矩阵、已解析发射器和真实水面送入本模块，输出三维补全提案。
# 【线程模型与不变量】任何推断都是离线候选，缺同图参照、支撑冲突、纹理缺失都不能自动进入原生游戏。
# 【安全修改指南（供人类与轻量 AI 阅读）】改分类时要核对原件及保留歧义反例，严禁把无模型、山体贴图或高光猜作热源。

from collections import defaultdict
from dataclasses import asdict
import math
from pathlib import PurePosixPath
import re
from statistics import median
from struct import unpack_from

from zenith_effect_map import emitters, resource_name, sunlight
from zenith_effect_sampler import SampleCloud, Support
from zenith_effect_overlay import audit, clear_environment

HEAT = re.compile(r"(?:torch|brazier|fire|lamp|furnace|lava)(?=\d|_|\.)")
LIGHT = re.compile(r"(?:fire|flame|torch|lamp|glow)(?=\d|_|\.|red|blue|white)")


def basename(path):
    return PurePosixPath(path).name.casefold()


def upright(matrix):
    up = matrix[4:7]
    length = math.hypot(*up)
    if not math.isfinite(length) or length < 1e-6 or up[1] < 0.98 * length:
        return None
    return length


def heat_models(objects):
    models = []
    for slot, name, matrix in objects:
        stem = basename(name)
        if not HEAT.search(stem) or "support" in stem or "firework" in stem:
            continue
        height = upright(matrix)
        if height is None or not all(map(math.isfinite, matrix)):
            continue
        if matrix[3::4] not in ((0.0, 0.0, 0.0, 1.0), [0.0, 0.0, 0.0, 1.0]):
            raise ValueError("invalid world frame")
        models.append((slot, resource_name(name), matrix[12:15], height))
    return models


def nearest_anchor(models, particle):
    # 世界高度及横向支撑必须同时相符；两件候选靠得太近则不把任一件认作锚点。
    x, y, z = particle["xyz"]
    pairs = []
    for slot, name, (a, b, c), scale in models:
        height = y - b
        distance = math.hypot(x - a, z - c)
        if 0.05 <= height <= 6.0 and distance <= min(0.6, 0.25 + height / 12):
            pairs.append((distance, slot, name, height / scale))
    if not pairs:
        return None
    pairs.sort()
    if len(pairs) > 1 and pairs[1][0] <= pairs[0][0] + 0.1:
        return None
    return pairs[0]


def training_matches(models, rows):
    refs = defaultdict(dict)
    occupied = set()
    for row in rows:
        if not LIGHT.search(basename(row["path"])):
            continue
        match = nearest_anchor(models, row)
        if match is None:
            continue
        distance, slot, name, local_y = match
        occupied.add(slot)
        group = refs[(name, row["path"])]
        if slot not in group or group[slot][0] > distance:
            group[slot] = (distance, local_y, row["index"])
    return refs, occupied


def same_model_templates(refs):
    result = defaultdict(list)
    for (name, path), group in refs.items():
        if len(group) < 2:
            continue
        height = median(value[1] for value in group.values())
        close = [row for row in group.values() if abs(row[1] - height) <= 0.15 * height]
        if len(close) >= 2 and 4 * len(close) >= 3 * len(group):
            result[name].append((height, min(close)[2], path))
    return {name: items[0] for name, items in result.items() if len(items) == 1}


def heat_sites(objects, rows):
    models = heat_models(objects)
    groups, occupied = training_matches(models, rows)
    templates = same_model_templates(groups)
    sites = []
    for slot, name, (x, y, z), scale in models:
        if slot in occupied or name not in templates:
            continue
        height, index, _ = templates[name]
        point = (x, y + height * scale, z)
        sites.append(Support(slot, point, 0.10, "heat", index))
    return sites, dict(models=len(models), paired=len(occupied), templates=len(templates))


def waterfall_edges(cells):
    # 真实中心间的离散水面梯度；没有共享边时不跨岛、跨层连线。
    edges = defaultdict(list)
    for patch in cells:
        polygon = [tuple(point) for point in patch["polygon"]]
        if not len(polygon) == 4 or "pool" not in patch:
            continue
        center = tuple(sum(coords) / 4.0 for coords in zip(*polygon))
        for a, b in zip(polygon, polygon[1:] + polygon[:1]):
            edges[tuple(sorted((a, b)))].append((center, patch["y"]))
    for key, adjacent in sorted(edges.items()):
        if len(adjacent) != 2:
            continue
        (start, upper), (end, lower) = adjacent
        width = math.dist(start, end)
        if width > 0 and abs(upper - lower) > 0.35 * width:
            x, z = (sum(pair) * 0.5 for pair in zip(*key))
            yield x, min(upper, lower), z


def water_sites(rows, water, first_slot):
    templates = [r for r in rows if "watersplash" in basename(r["path"])]
    if not templates:
        return []
    proposals = []
    for index, point in enumerate(waterfall_edges(water)):
        best = min(templates, key=lambda r: math.dist(point, r["xyz"]))
        proposals.append(Support(first_slot + index, point, 0.05, "foam", best["index"]))
    return proposals


def scene_plan(digest, objects, rows, water, sun):
    heat, report = heat_sites(objects, rows)
    first_slot = max((o[0] for o in objects), default=-1) + 1
    foam = water_sites(rows, water, first_slot)
    cloud = SampleCloud(heat + foam, [r["xyz"] for r in rows], int(digest[:16], 16))
    plans = []
    for item in cloud.sample():
        record = asdict(item)
        record["effect"] = rows[item.support.template]["path"]
        plans.append(record)
    return dict(source=digest, heat=report, heatCandidates=len(heat), foamCandidates=len(foam),
                additions=plans, fromAnnulus=cloud.from_shell, directionalLight=sun,
                unverified=["canopy_aperture", "wind_exposure", "unlocked_boundary", "render_cost"],
                installed=False)


def inspected_plan(view):
    objects = [(i, name, unpack_from("<16f", view.body, at - 52)) for i, name, xyz, at in view.objects()]
    report = scene_plan(view.sha, objects, list(emitters(view)), view.pools(), sunlight(view))
    if not clear_environment(view):
        report["unverified"].append("environment_layer")
        report["deferred"] = len(report["additions"])
        report["additions"] = []
    report["binaryAudit"] = audit(view, report["additions"])
    return report
