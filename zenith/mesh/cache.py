"""【模块职责】为每个简化网格执行可复现的 Forsyth 顶点缓存排序并独立重数缺失数。
【上游入口与下游输出】传入三角索引和缓存大小；返回原面 ID 的完整排列、排序前后 ACMR。
【线程模型与不变量】只重排完整面，不逆绕序、不改变顶点、材质或骨骼数据。
【安全修改指南（供人类与轻量 AI 阅读）】缓存 16 与 32 均要报告，不能只挑最好阈值。
"""

from collections import defaultdict
import heapq
import math

import numpy as np


def checked_faces(faces):
    indices = np.asarray(faces)
    if indices.ndim != 2 or indices.shape[1] != 3 or not len(indices):
        raise ValueError("Expected nonempty indexed triangles")
    if not np.issubdtype(indices.dtype, np.integer) or indices.min() < 0:
        raise ValueError("Invalid cache input")
    ordered = np.sort(indices, axis=1)
    if np.any(ordered[:, :2] == ordered[:, 1:]):
        raise ValueError("Cache ordering refuses degenerate triangles")
    return indices


def acmr(faces, slots):
    cache = []
    misses = 0
    for index in faces.ravel().tolist():
        if index in cache:
            cache.remove(index)
        else:
            misses += 1
        cache.insert(0, index)
        del cache[slots:]
    return misses / len(faces)


def score_vertex(position, valence, slots):
    base = 0.0
    if valence == 0:
        return -1.0
    if 0 <= position < 3:
        base = .75
    elif position >= 3:
        base = (1.0 - (position - 3) / (slots - 3))**1.5
    return base + 2.0 / math.sqrt(valence)


class Reorder:
    def __init__(self, faces, slots):
        self.faces = faces.tolist()
        self.slots = slots
        self.vertex_faces = defaultdict(set)
        for index, row in enumerate(self.faces):
            for vertex in row:
                self.vertex_faces[vertex].add(index)
        self.most_recent = []
        self.heap = []
        self.revision = [0] * len(faces)
        self.used = [False] * len(faces)
        for index in range(len(faces)):
            self.schedule(index, {})

    def schedule(self, face, ranks):
        self.revision[face] += 1
        score = sum(score_vertex(ranks.get(vertex, -1), len(self.vertex_faces[vertex]), self.slots)
                    for vertex in self.faces[face])
        heapq.heappush(self.heap, (-score, face, self.revision[face]))

    def emit(self, face):
        self.used[face] = True
        old = set(self.most_recent)
        for vertex in self.faces[face]:
            self.vertex_faces[vertex].remove(face)
            if vertex in self.most_recent:
                self.most_recent.remove(vertex)
            self.most_recent.insert(0, vertex)
        del self.most_recent[self.slots:]
        new = {vertex: index for index, vertex in enumerate(self.most_recent)}
        changed = set().union(*(self.vertex_faces[index] for index in old | new.keys()))
        for current in sorted(changed):
            self.schedule(current, new)

    def order(self):
        result = []
        while self.heap:
            _, face, version = heapq.heappop(self.heap)
            if not self.used[face] and version == self.revision[face]:
                result.append(face)
                self.emit(face)
        if len(result) != len(self.faces):
            raise ValueError("Cache ranking lost an input face")
        return np.asarray(result, dtype=np.int64)


def optimize(faces, slots=32):
    faces = checked_faces(faces)
    if not isinstance(slots, int) or not 4 <= slots <= 128:
        raise ValueError("Invalid vertex cache size")
    permutation = Reorder(faces, slots).order()
    result = faces[permutation]
    before, after = acmr(faces, slots), acmr(result, slots)
    if after > before:
        permutation = np.arange(len(faces), dtype=np.int64)
        result = faces[permutation]
    report = {str(size): {"input": acmr(faces, size), "output": acmr(result, size)} for size in (16, 32)}
    return permutation, report
