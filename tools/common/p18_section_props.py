"""原创双孔展板、非凸侧口与可分离多岛。尺寸为任意展示单位，不需磁盘素材。"""


def cells():
    return [
        (x, y)
        for x in range(7)
        for y in range(5)
        if (x, y) not in {(2, 2), (4, 2), (0, 0), (0, 1)}
    ]


def tile(parts=None, shift=0.0, zmin=-1.0, zmax=1.0):
    filled = set(cells() if parts is None else parts)
    points = []
    lookup = {}
    faces = []

    def vertex(x, y, z):
        v = (x - 3.5 + shift, y - 2.5, z)
        if v not in lookup:
            lookup[v] = len(points)
            points.append(list(v))
        return lookup[v]

    def quad(a, b, c, d):
        faces.extend(([a, b, c], [a, c, d]))

    for x, y in sorted(filled):
        corners = [(x, y), (x + 1, y), (x + 1, y + 1), (x, y + 1)]
        lower = [vertex(a, b, zmin) for a, b in corners]
        upper = [vertex(a, b, zmax) for a, b in corners]
        quad(*reversed(lower))
        quad(*upper)
        for i, (dx, dy) in enumerate(((0, -1), (1, 0), (0, 1), (-1, 0))):
            if (x + dx, y + dy) not in filled:
                j = (i + 1) % 4
                quad(lower[i], lower[j], upper[j], upper[i])
    return dict(
        positions=points,
        triangles=faces,
        uv=[[x * 0.1 + 0.4, y * 0.15 + 0.4] for x, y, z in points],
    )


def archipelago():
    left = tile()
    right = tile(shift=9)
    k = len(left["positions"])
    left["triangles"].extend([k + i for i in face] for face in right["triangles"])
    left["positions"].extend(right["positions"])
    left["uv"].extend(right["uv"])
    return left


def reference_boxes(shift=0.0, zmin=-1.0, zmax=1.0):
    """彼此不相交的 1×1×h 长方体；供独立解析质量、质心和惯量对照。"""
    mid = (zmax + zmin) / 2
    return [([x - 3 + shift, y - 2, mid], [1, 1, zmax - zmin]) for x, y in cells()]
