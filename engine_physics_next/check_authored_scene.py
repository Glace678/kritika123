# 【模块职责】独立验证原创场景 ABI 的实际碰撞、力矩与碎片。
# 【上游入口与下游输出】读取明确给出的本地测试库，输出实测 JSON。
# 【线程模型与不变量】测试进程独占输入，并检查失败输出未被覆盖。
# 【安全修改指南】只运行本机已验证的自编译库，禁止使用 python -O 跳过断言。
from ctypes import *
import json
import math
import sys
import os
from collections import Counter
from pathlib import Path

if not __debug__:
    raise RuntimeError("Run this verifier without optimized assertions")

V, Q, U = c_double * 3, c_double * 4, c_uint32
class Geometry(Structure):
    _fields_ = [('center', V), ('attitude', Q), ('half', V), ('origin', V), ('rig', Q),
                ('seed', U), ('padding', U)]
class Joint(Structure):
    _fields_ = [('parent', c_int32), ('padding', U), ('local', V), ('radius', c_double), ('inv', c_double)]
class Control(Structure):
    _fields_ = [('tick', U), ('padding', U), ('start', V), ('end', V), ('power', c_double)]
class Hit(Structure):
    _fields_ = [('tick', U), ('kind', U), ('joint', U), ('shards', U), ('time', c_double),
                ('point', V), ('impulse', V), ('anchor', V), ('torque', V), ('omega', V)]
class Shard(Structure):
    _fields_ = [('count', U), ('triangles', U), ('xyz', V * 64), ('faces', (c_uint8 * 3) * 128)]

native = CDLL(str(Path(sys.argv[1]).resolve())).kpu_authored_scene_v1
native.argtypes = [POINTER(Geometry), POINTER(Joint), U, POINTER(Control), U, POINTER(Hit), POINTER(Shard)]
native.restype = c_int
EPS = 1e-12

def cross(a, b):
    return (a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0])

def sub(a, b):
    return tuple(x - y for x, y in zip(a, b))

def run(g, rig, controls):
    observations = (Hit * len(controls))()
    pieces = (Shard * 20)()
    memset(addressof(observations), 0x43, sizeof(observations))
    memset(addressof(pieces), 0x58, sizeof(pieces))
    original = bytes(observations), bytes(pieces)
    status = native(byref(g), (Joint * len(rig))(*rig), len(rig),
                    (Control * len(controls))(*controls), len(controls), observations, pieces)
    if status:
        assert original == (bytes(observations), bytes(pieces))
    return status, observations, pieces

def volume(piece, center, half, rotated):
    edges = Counter()
    total = 0.
    vertices = [sub(v, center) for v in piece.xyz[:piece.count]]
    for x, y, z in vertices:
        coordinates = (y, -x, z) if rotated else (x, y, z)
        assert all(abs(v) <= limit + 8e-8 for v, limit in zip(coordinates, half))
    for a, b, c in piece.faces[:piece.triangles]:
        assert len({a, b, c}) == 3 and max(a, b, c) < piece.count
        for edge in [(a, b), (b, c), (c, a)]:
            edges[edge] += 1
        total += sum(x * y for x, y in zip(vertices[a], cross(vertices[b], vertices[c]))) / 6.
    assert all(count == 1 and edges[(b, a)] == 1 for (a, b), count in edges.items())
    assert total > 0
    return total

def cmd(tick, start, end, power=9.):
    return Control(tick, 0, V(*start), V(*end), power)

identity = Q(1, 0, 0, 0)
right = Q(math.sqrt(.5), 0, 0, math.sqrt(.5))
half = V(.25, .8, .25)
axis = Geometry(V(3, 3, 3), identity, half, V(9, 3, 3), identity, 20261219, 0)
turned = Geometry(V(3, 3, 3), right, half, V(9, 3, 3), right, 12262, 0)
rig = [Joint(-1, 0, V(0, 0, 0), 0, 0), Joint(0, 0, V(0, 1, 0), .115, 1.75)]
probe = cmd(2, (3.55, 3, 1.5), (3.55, 3, 4.5))
assert run(axis, rig, [probe])[1][0].kind == 0
status, hits, pieces = run(turned, rig, [cmd(1, probe.start, probe.end, 2), probe, cmd(5, probe.start, probe.end)])
assert status == 0
assert [(h.tick, h.kind, h.shards) for h in hits] == [(1, 1, 0), (2, 1, 20), (5, 0, 20)]
# Independent slab front: 3 - .25 - weapon skin; z decreases before contact.
assert abs(hits[1].point[2] - (3 - .25 - .035)) < 1e-5
unrot = cmd(1, (3, 3, 1.5), (3, 3, 4.5))
status, unrot_hits, unrot_pieces = run(axis, rig, [unrot])
assert status == 0 and unrot_hits[0].kind == 1
expected = 8 * math.prod(half)
errors = [abs(sum(volume(piece, g.center, g.half, posed) for piece in ps) - expected) / expected
          for g, ps, posed in [(axis, unrot_pieces, False), (turned, pieces, True)]]
assert max(errors) < 1e-5

torques = []
for g, a, b in [(axis, (8, 3.5, 3.05), (10, 3.5, 3.05)), (turned, (8.5, 2, 3.05), (8.5, 4, 3.05))]:
    status, hs, _ = run(g, rig, [cmd(51, a, b), cmd(80, b, a)])
    assert status == 0 and [h.kind for h in hs] == [2, 2]
    for h in hs:
        assert h.joint == 1 and h.shards == 0 and tuple(h.anchor) == tuple(g.origin)
        hand = cross(sub(h.point, g.origin), h.impulse)
        assert max(map(abs, sub(hand, h.torque))) < EPS
        assert max(map(abs, sub(tuple(1.75 * x for x in hand), h.omega))) < EPS
    assert abs(hs[0].torque[2] + hs[1].torque[2]) < EPS and hs[0].torque[2] < -4
    torques.append([list(h.torque) for h in hs])
assert run(turned, rig, [cmd(1, (8, 3.5, 3.05), (10, 3.5, 3.05))])[1][0].kind == 0
assert run(axis, rig, [probe, probe])[0] == -1
assert run(axis, rig, [cmd(1, (0, 0, 0), (0, 0, 5))])[0] == -1
assert run(axis, rig, [cmd(1, (0, 0, 0), (0, 0, 1), math.nan)])[0] == -1
assert run(axis, [rig[0], Joint(1, 0, V(0, 1, 0), .1, 1.)], [probe])[0] == -1
axis.attitude[0] = 3
assert run(axis, rig, [probe])[0] == -1
axis.attitude[0] = 1
axis.center[0] = 15.9
assert run(axis, rig, [probe])[0] == -1
print(json.dumps({'pid':os.getpid(), 'world_volume_relative_errors':errors, 'torques':torques,
                  'rotated_hit_time':hits[1].time, 'invalid_inputs_untouched':6}))
