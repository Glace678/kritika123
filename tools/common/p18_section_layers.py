"""将早期盖面的独立材质与平面 UV 带入后续剖分；不覆盖原外皮 UV，也不复制顶点。"""



def diff(a, b):
    return [x - y for x, y in zip(a, b, strict=True)]


def dot(a, b):
    return sum(x * y for x, y in zip(a, b, strict=True))


def cross(a, b):
    return [
        a[1] * b[2] - a[2] * b[1],
        a[2] * b[0] - a[0] * b[2],
        a[0] * b[1] - a[1] * b[0],
    ]


class Coating:
    def __init__(self, shape, layer):
        f = shape["triangles"][shape["cap_begin"]]
        self.o = shape["positions"][f[0]]
        self.n = shape["cap_normal"]
        self.u = shape["cap_tangent"]
        self.v = cross(self.n, self.u)
        self.lo, hi = shape["cap_uv_bounds"]
        self.span = diff(hi, self.lo)
        self.layer = layer

    def map(self, points):
        offsets = [diff(p, self.o) for p in points]
        if any(abs(dot(p, self.n)) > 1e-8 for p in offsets):
            return None
        result = []
        for p in offsets:
            raw = (dot(p, self.u), dot(p, self.v))
            for value, lo, width in zip(raw, self.lo, self.span, strict=True):
                result.append((value - lo) / width)
        return result


def inherited(shape, coatings):
    rows = []
    xyz = shape["positions"]
    for i, face in enumerate(shape["triangles"][: shape["cap_begin"]]):
        points = [xyz[k] for k in face]
        for coat in reversed(coatings):
            uv = coat.map(points)
            if uv is not None:
                rows.append((i, coat.layer, uv))
                break
    return rows
