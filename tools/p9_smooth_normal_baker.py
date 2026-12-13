#!/usr/bin/env python3
"""Area-weighted extrusion vectors shared by equal positions; keep original chart normals and UVs separate."""

import numpy as np


def unit(v, fallback):
    d = np.linalg.norm(v, axis=-1, keepdims=True)
    return np.where(d > 1.0e-12, v / np.maximum(d, 1.0e-12), fallback)


def bake(p, f):
    pos, groups = np.unique(p, axis=0, return_inverse=True)
    groups = groups.ravel()
    a, b, c = p[f].transpose(1, 0, 2)
    area = np.cross(b - a, c - a)
    local = np.zeros_like(p)
    for i in range(3):
        np.add.at(local, f[:, i], area)
    aggregate = np.zeros_like(pos)
    np.add.at(aggregate, groups, local)
    direction = unit(aggregate, np.array([0.0, 1.0, 0.0]))[groups]
    normal = unit(local, direction)
    seq = np.argsort(groups)
    same = np.diff(groups[seq]) == 0

    def gap(stream):
        return float(
            np.max(np.linalg.norm(np.diff((p + stream * 0.003)[seq], axis=0)[same], axis=1), initial=0)
        )

    return (
        normal,
        direction,
        dict(splitCopies=int(same.sum()), sourceOffsetGapM=gap(normal), bakedOffsetGapM=gap(direction)),
    )
