"""【模块职责】从已核下星匹配追踪二维方格的反向对偶支路。
【上游入口与下游输出】原临界边、面及边界关联；返回旁观路线和真实终止类别。
【线程模型与不变量】只读原复形；每次跨过当前面的唯一匹配边，不允许重复面。
【安全修改指南】边界不扩展、不补洞，临界面不是三维/原版局部极值。
"""
from collections import defaultdict


def face_incidence(cells, boundaries):
    incident = defaultdict(list)
    for face, border in zip(cells, boundaries, strict=True):
        if face.dimension == 2:
            for edge in border:
                incident[edge].append(face.corners)
    if any(len(squares) > 2 for squares in incident.values()):
        raise ValueError("Embedded floor edge has more than two incident squares")
    return incident


def trace(start, face, matched, critical_faces, incident, cells):
    points = [cells[start].corners]
    visited = set()
    while True:
        if face in visited:
            raise ValueError("Lower-star dual ascent revisited a face")
        visited.add(face)
        points.append(face)
        if face in critical_faces:
            return dict(points=points, endpoint="critical-face")
        edge = matched[face]
        points.append(cells[edge].corners)
        if len(incident[edge]) == 1:
            return dict(points=points, endpoint="boundary")
        face = next(other for other in incident[edge] if other != face)


def ascending(cells, boundaries, pairs, critical):
    incident = face_incidence(cells, boundaries)
    matched = {cells[high].corners: low for low, high in pairs if cells[high].dimension == 2}
    critical_faces = {cells[index].corners for index in critical if cells[index].dimension == 2}
    visible = []
    count = 0
    points = 0
    for index in critical:
        if cells[index].dimension != 1 or not incident[index]:
            continue
        branches = [trace(index, face, matched, critical_faces, incident, cells) for face in incident[index]]
        count += 1
        take = sum(len(branch["points"]) for branch in branches)
        if len(visible) < 16 and points + take <= 3072:
            visible.append(dict(edge=cells[index].corners, branches=branches, boundarySides=2 - len(branches)))
            points += take
    return dict(edges=visible, total=count)
