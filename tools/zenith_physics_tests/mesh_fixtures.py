# 【模块职责】构造原创凹截面、环孔、分离多岛和真实房间碎片的确定性局部网格测试集。
# 【上游入口与下游输出】slice_check.py 读取索引三角面和解析截面，独立检查方向、孔洞与边界。
# 【线程模型与不变量】同一顶点只存一次，环孔内壁的方向与外壁相反，测试不依赖第三方模型。
# 【安全修改指南（供人类与轻量 AI 阅读）】夹角、平移、退化和穿孔样本均须保留，不允许用凸包代替凹输入。
import math
import random


def quad(dst, a, b, c, d):
    dst.extend(([a, b, c], [a, c, d]))


def ring(n, radius, y, star):
    points = []
    for i in range(n):
        angle = 2 * math.pi * i / n
        r = radius * (1 - star * (i % 2))
        points.append([r * math.cos(angle), r * math.sin(angle), y])
    return points


def prism(n=16, hole=False, star=.32):
    points = ring(n, 1, -.75, star) + ring(n, 1, .75, star)
    faces = []
    if hole:
        points += ring(n, .29, -.75, 0) + ring(n, .29, .75, 0)
    else:
        points += [[0., 0., -.75], [0., 0., .75]]
    for i in range(n):
        j = (i + 1) % n
        quad(faces, i, j, n + j, n + i)
        if hole:
            quad(faces, 2 * n + i, 3 * n + i, 3 * n + j, 2 * n + j)
            quad(faces, i, 2 * n + i, 2 * n + j, j)
            quad(faces, n + i, n + j, 3 * n + j, 3 * n + i)
        else:
            faces.extend(([2 * n, j, i], [2 * n + 1, n + i, n + j]))
    uv = [[x * .25 + z * .1, y * .5] for x, y, z in points]
    return dict(positions=points, triangles=faces, normals=[[0., 0., 1.]] * len(points),
                tangents=[[1., 0., 0.]] * len(points), uv=uv)


def islands():
    first = prism(8)
    other = prism(12, True)
    offset = len(first["positions"])
    first["positions"].extend([x + 3, y, z] for x, y, z in other["positions"])
    first["triangles"].extend([i + offset for i in face] for face in other["triangles"])
    first["uv"].extend([u + .75, v] for u, v in other["uv"])
    for field in ("normals", "tangents"):
        first[field].extend(other[field])
    return first


def plane(seed):
    draw = random.Random(seed)
    azimuth = draw.uniform(0, 2 * math.pi)
    vertical = draw.uniform(-1, 1)
    radius = math.sqrt(1 - vertical * vertical)
    return [radius * math.cos(azimuth), radius * math.sin(azimuth), vertical, draw.uniform(-.28, .28)]
