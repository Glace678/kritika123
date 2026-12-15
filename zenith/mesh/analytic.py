"""【模块职责】构造不含商业资产的解析球面与等面积球面法线，供示例和独立数学验收使用。
【上游入口与下游输出】查看器和验证脚本调用；返回有向三角、每顶点 UV、非均匀分布几何数据。
【线程模型与不变量】固定整数索引；所有点来自单位球面，非均匀参数不会翻转三角。
【安全修改指南（供人类与轻量 AI 阅读）】不要只挑一张网格报告；必须保留网格规模、非均匀度和误差统计。
"""

import numpy as np


def sphere_faces(rows, columns):
    def index(row, column):
        return 1 + row * columns + column % columns

    south = 1 + (rows - 1) * columns
    faces = []
    for index_column in range(columns):
        faces.append((0, index(0, index_column), index(0, index_column + 1)))
        for row in range(rows - 2):
            first = index(row, index_column)
            second = index(row + 1, index_column)
            third = index(row + 1, index_column + 1)
            fourth = index(row, index_column + 1)
            faces.extend(((first, second, third), (first, third, fourth)))
        faces.append((index(rows - 2, index_column), south, index(rows - 2, index_column + 1)))
    return np.asarray(faces, dtype=np.int64)


def sphere(rows, columns, irregular=.35, azimuth_bias=0.0):
    if not (4 <= rows <= 128 and 6 <= columns <= 192 and 0 <= irregular <= 1):
        raise ValueError("Invalid lattice dimensions or irregularity")
    inclination = (np.pi / rows * np.arange(1, rows))[:, None]
    incline = inclination + irregular * np.sin(2.0 * inclination) / rows
    azimuth = (2 * np.pi / columns * np.arange(columns))[None, :]
    angle = azimuth + irregular * np.sin(3.0 * azimuth + .8 * incline + azimuth_bias) / columns
    x_axis = np.sin(incline) * np.cos(angle)
    y_axis = np.sin(incline) * np.sin(angle)
    z_axis = np.broadcast_to(np.cos(incline), x_axis.shape)
    rings = np.stack((x_axis, y_axis, z_axis), axis=-1).reshape(-1, 3)
    points = np.concatenate(([[0., 0., 1.]], rings, [[0., 0., -1.]]))
    tex = np.stack(((angle.ravel() % (2 * np.pi)) / (2 * np.pi),
                    np.broadcast_to(incline, x_axis.shape).ravel() / np.pi), axis=-1)
    uv = np.concatenate(([[.5, 0.]], tex, [[.5, 1.]]))
    return points, sphere_faces(rows, columns), uv


def equal_area_directions(count, phase):
    positions = np.arange(count, dtype=np.float64)
    golden_ratio = (1 + np.sqrt(5.0)) * .5
    height = 1.0 - 2.0 * (positions + .5) / count
    radial = np.sqrt(1.0 - height**2)
    phi = 2.0 * np.pi * ((positions / golden_ratio + phase) % 1)
    return np.stack((radial * np.cos(phi), radial * np.sin(phi), height), axis=1)
