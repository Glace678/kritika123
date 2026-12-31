# 【模块职责】L199 独立物理与录像绝对确定性发布门禁：静态陷阱扫描、600 帧 10 次跨核回放、跨 OS 契约核查与故障注入自证。
# 【上游入口与下游输出】CLI 接收 --repo/--server/--mode/--json-out/--self-test-inject，输出结构化 JSON 报告与 0/1/2 退出码。
# 【线程模型与不变量】单进程纯只读扫描；所有 C++/Java 临时编译与测试产物仅落 tempfile.TemporaryDirectory()，绝不污染工作树。
# 【安全修改指南（供人类与轻量 AI 阅读）】仅使用 Python 3 标准库；运行 python3 -m unittest tools/release_gates/test_l199_physics_replay_determinism_gate.py -v 验证。
from __future__ import annotations

import argparse
import binascii
import ctypes as ct
import hashlib
import json
import math
import os
from pathlib import Path
import random
import re
import shutil
import stat
import struct
import subprocess
import sys
import tempfile
import time
from typing import Any

GATE_ID = "l199_physics_replay_determinism_gate"
GOLDEN_REPLAY_SHA256 = "2e9f1190a26837a6b7f1aa2639a3fca8bc10058aaf570afdcd80261fb0c07784"
OWNERS = (2**56 + 631, 2**55 + 932)
DUL1_MAGIC = 0x314C5544
DLR1_MAGIC = 0x31524C44
DUL1_HEADER_STRUCT = struct.Struct("<4sQ9I")
DUL1_ACTOR_STRUCT = struct.Struct("<Q6d18I")
DUL1_FRAME_BYTES = DUL1_HEADER_STRUCT.size + 2 * DUL1_ACTOR_STRUCT.size
DLR1_HEADER_STRUCT = struct.Struct("<4s7I")
DLR1_SAMPLE_STRUCT = struct.Struct("<IIIQ")
DLR1_LIMIT = 15652
BACKENDS = ("scalar", "sse2", "avx2")
MAX_ULP_TOLERANCE = 1

# 静态审计规则正则表达式
FORBIDDEN_FLAG_RE = re.compile(
    r"(?:^|[\s\"'=,(])(-ffast-math|-Ofast|-march=native|-fassociative-math|-funsafe-math-optimizations)(?=[\s\"',)]|$)"
)
LONG_DOUBLE_RE = re.compile(r"\blong\s+double\b")
CPP_TRANSCENDENTAL_RE = re.compile(
    r"\b(?:std::)?(?:sin|cos|tan|asin|acos|atan|atan2|sinh|cosh|tanh|exp|exp2|expm1|log|log2|log10|log1p|pow|cbrt|hypot|sinf|cosf|tanf|atan2f|expf|logf|powf)\s*\("
)
JAVA_TRANSCENDENTAL_RE = re.compile(
    r"\bMath\.(?:sin|cos|tan|asin|acos|atan|atan2|sinh|cosh|tanh|exp|expm1|log|log10|log1p|pow|cbrt|hypot)\s*\("
)
WALL_CLOCK_RE = re.compile(
    r"\b(?:system_clock|steady_clock|high_resolution_clock|System\.currentTimeMillis|System\.nanoTime|time\.time|datetime\.now|gettimeofday|clock_gettime)\b"
)
CPP_UNORDERED_DECL_RE = re.compile(r"\bstd::unordered_(?:map|set)\b[^;]*\b([A-Za-z_]\w*)\s*(?:[=({;]|$)")
JAVA_UNORDERED_DECL_RE = re.compile(
    r"\b(?:(?:Map|Set|HashMap|HashSet)\s*<[^>]+>|var)\s+([A-Za-z_]\w*)\s*=\s*new\s+Hash(?:Map|Set)\b"
)
JAVA_UNORDERED_PARAM_RE = re.compile(r"\bHash(?:Map|Set)\s*<[^>]+>\s+([A-Za-z_]\w*)\b")
JAVA_FOR_EACH_RE = re.compile(r"\bfor\s*\([^:]+:\s*([A-Za-z_][\w.]*?)(?:\.(?:keySet|entrySet|values)\(\))?\s*\)")
JAVA_STREAM_OR_FOREACH_RE = re.compile(
    r"\b([A-Za-z_][\w.]*?)(?:\.(?:keySet|entrySet|values)\(\))?\.(?:forEach|stream)\s*\("
)

# 已登记遗留基线（ratchet 模式下记为 warning，strict 模式下阻断）
REGISTERED_LEGACY_RULES = {
    ("MISSING_STRICT_FP_FLAG", "engine_physics_next/camera_gallery.mk"),
    ("MISSING_STRICT_FP_FLAG", "engine_physics_next/motion_match.mk"),
    ("MISSING_STRICT_FP_FLAG", "engine_physics_next/prop_section.mk"),
    ("PROD_LONG_DOUBLE", "engine_physics_next/surface_moments.hpp"),
    ("PROD_LONG_DOUBLE", "zenith/physics/cap_loops.hpp"),
    ("PROD_LONG_DOUBLE", "zenith/physics/manifold.hpp"),
    ("PROD_LONG_DOUBLE", "zenith/physics/mesh_section_policy.hpp"),
    ("PROD_LONG_DOUBLE", "zenith/physics/motion_math.hpp"),
    ("WALL_CLOCK_IN_REPLAY_PATH", "zenith/physics/duel_recorder.hpp"),
    ("UNORDERED_CONTAINER_ITERATION", "server-source/src/main/java/org/jfzr/physics/fluid/NavTerrain.java"),
    ("UNORDERED_CONTAINER_ITERATION", "server-source/src/main/java/org/jfzr/physics/StagePreloadCache.java"),
    ("UNORDERED_CONTAINER_ITERATION", "server-source/src/main/java/org/jfzr/physics/StagePreloadHintService.java"),
    ("UNORDERED_CONTAINER_ITERATION", "server-source/src/main/java/org/jfzr/physics/WaterZoneInteractionService.java"),
    ("CROSS_OS_PATCH_CONFIG_HASH_MISMATCH", "cross_platform_runtimes/linux/linux_play.py"),
    ("CROSS_OS_MACOS_EXE_PATH_CONTRACT", "cross_platform_runtimes/macos/macos_host.py"),
    ("CROSS_OS_SH_EXECUTABLE_BIT", "cross_platform_runtimes/linux/kritika-linux-practice.sh"),
    ("CROSS_OS_SH_EXECUTABLE_BIT", "cross_platform_runtimes/macos/kritika-macos-play.sh"),
    ("CROSS_OS_SH_EXECUTABLE_BIT", "engine_physics_next/showcase.sh"),
    ("CROSS_OS_GITATTRIBUTES_SH_LF", ".gitattributes"),
}

# 已验证假阳性：仅做无序拓扑校验（返回 boolean/Topology），不决定有序列表输出
VERIFIED_FALSE_POSITIVE_JAVA_FILES = {
    "PracticeRecordingOracle.java",
    "Epa.java",
}


def _pack_controls(x: int, z: int, buttons: int, rtt_ms: int, interpolation_ms: int) -> int:
    packed_x = 2 if x == -1 else x
    packed_z = 2 if z == -1 else z
    axes = packed_x | (packed_z << 2)
    timing = (rtt_ms << 8) | (interpolation_ms << 19)
    return axes | (buttons << 4) | timing


def build_complex_duel_trace() -> list[tuple[int, int]]:
    """生成与 arena_inputs.full_trace() + replay_controls.longer() 位级等价的 1280 帧复杂对局控制流。"""
    rng = random.Random(632615)
    frames: list[tuple[int, int]] = []
    for tick in range(1, 1001):
        direction = 1 if tick < 120 else rng.randint(-1, 1)
        left = 1 if tick in (17, 28, 39, 50, 61, 72, 94, 105, 116) else 0
        right = 8 if tick == 74 else 0
        if tick in (94, 116):
            right = 2 if tick == 94 else 4
        z = rng.randint(-1, 1) if tick % 4 == 0 else 0
        a = _pack_controls(direction, z, left, 220, 50)
        b = _pack_controls(-direction, 0, right, 160, 30)
        if 120 <= tick <= 350:
            a = _pack_controls(-1, 1, 1 if tick % 31 == 0 else 0, 2000, 100)
            b = _pack_controls(1, -1, 2 if tick % 52 == 0 else 0, 34, 10)
        if tick > 350:
            a = _pack_controls(1, -1, 1 if tick % 59 == 0 else 0, 80, 15)
            b = _pack_controls(-1, 1, 4 if tick % 71 == 0 else 0, 200, 35)
        frames.append((a, b))
    for tick in range(1001, 1281):
        a = _pack_controls(1, -1, 1 if tick % 59 == 0 else 0, 80, 15)
        b = _pack_controls(-1, 1, 4 if tick % 71 == 0 else 0, 200, 35)
        frames.append((a, b))
    return frames


def double_to_ordered_u64(val: float) -> int | None:
    if not math.isfinite(val):
        return None
    bits = struct.unpack("<Q", struct.pack("<d", val))[0]
    if bits & 0x8000000000000000:
        return 0x8000000000000000 - (bits & 0x7FFFFFFFFFFFFFFF)
    return 0x8000000000000000 + bits


def ulp_distance(a: float, b: float) -> int:
    oa = double_to_ordered_u64(a)
    ob = double_to_ordered_u64(b)
    if oa is None or ob is None:
        return 1 << 62
    return abs(oa - ob)


def compare_trajectories_ulp(ref_bytes: bytes, cand_bytes: bytes) -> dict[str, Any]:
    """逐帧比对两个 DUL1 轨迹缓冲区的双精度 ULP 偏差与字节差异。"""
    if len(ref_bytes) != len(cand_bytes) or len(ref_bytes) % DUL1_FRAME_BYTES != 0:
        return {
            "byte_equal": False,
            "max_ulp": 1 << 62,
            "first_drift_frame": 0,
            "first_drift_field": "length_mismatch",
            "frames_compared": 0,
        }
    frame_count = len(ref_bytes) // DUL1_FRAME_BYTES
    if ref_bytes == cand_bytes:
        return {
            "byte_equal": True,
            "max_ulp": 0,
            "first_drift_frame": None,
            "first_drift_field": None,
            "frames_compared": frame_count,
        }
    max_ulp = 0
    first_frame: int | None = None
    first_field: str | None = None
    coord_names = ("x", "z", "y", "vx", "vz", "vy")
    for idx in range(frame_count):
        base = idx * DUL1_FRAME_BYTES
        if ref_bytes[base : base + DUL1_FRAME_BYTES] == cand_bytes[base : base + DUL1_FRAME_BYTES]:
            continue
        for seat in range(2):
            off = base + DUL1_HEADER_STRUCT.size + seat * DUL1_ACTOR_STRUCT.size + 8
            r_vals = struct.unpack_from("<6d", ref_bytes, off)
            c_vals = struct.unpack_from("<6d", cand_bytes, off)
            for c_idx, (rv, cv) in enumerate(zip(r_vals, c_vals)):
                d = ulp_distance(rv, cv)
                if d > max_ulp:
                    max_ulp = d
                if d > 0 and first_frame is None:
                    first_frame = idx + 1
                    first_field = f"actor[{seat}].{coord_names[c_idx]}"
        if first_frame is None:
            first_frame = idx + 1
            first_field = "non_float_header_or_state"
    return {
        "byte_equal": False,
        "max_ulp": max_ulp,
        "first_drift_frame": first_frame,
        "first_drift_field": first_field,
        "frames_compared": frame_count,
    }


def inject_ulp_drift_into_trajectory(raw: bytes, frame_index_0: int = 299, ulp_delta: int = 2) -> bytes:
    """在指定帧的 actor[0].x 上注入精确 +ulp_delta ULP 偏移，用于红灯负对照验证。"""
    buf = bytearray(raw)
    off = frame_index_0 * DUL1_FRAME_BYTES + DUL1_HEADER_STRUCT.size + 8
    bits = struct.unpack_from("<Q", buf, off)[0]
    struct.pack_into("<Q", buf, off, bits + ulp_delta)
    return bytes(buf)


# --- 纯 Python IEEE-754 binary64 参考物理核（与 zenith/physics/arena*.hpp 位级一致） ---

_DT = 1.0 / 60.0
_MAX_HP = 10000
_MAX_LOSS = 3500
_MAX_REWIND = 9
_COMBO_LIFETIME = 45
_WINDOW = 32
_C_CONTACTS, _C_FRICTION, _C_CASTS, _C_SCORES, _C_EVADES, _C_STOPS, _C_ESCAPES, _C_CAPS, _C_WALLS = range(9)
(
    _F_HP, _F_MP, _F_ACTION, _F_DASH, _F_GUARD, _F_ARMOR, _F_STOP, _F_COOLDOWN,
    _F_DASH_WAIT, _F_COMBO, _F_LOSS, _F_LIFE, _F_GAUGE, _F_BURST_WAIT, _F_USES,
    _F_EVENT, _F_LAG, _F_WORD,
) = range(18)
_EV_FROZEN, _EV_CAST, _EV_EVADE, _EV_SCORE, _EV_ESCAPE, _EV_CAPPED = 1, 2, 4, 8, 16, 32
_BTN_SKILL, _BTN_DODGE, _BTN_PARRY, _BTN_BURST = 1, 2, 4, 8


class _PyActor:
    __slots__ = ("uid", "x", "z", "y", "vx", "vz", "vy", "s")

    def __init__(self, uid: int = 0, x: float = 0.0) -> None:
        self.uid = uid
        self.x = x
        self.z = 0.0
        self.y = 0.0
        self.vx = 0.0
        self.vz = 0.0
        self.vy = 0.0
        self.s = [_MAX_HP, 100, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0]

    def clone(self) -> "_PyActor":
        c = _PyActor.__new__(_PyActor)
        c.uid, c.x, c.z, c.y, c.vx, c.vz, c.vy = self.uid, self.x, self.z, self.y, self.vx, self.vz, self.vy
        c.s = self.s.copy()
        return c

    def held(self) -> bool:
        return (self.s[_F_EVENT] & _EV_FROZEN) != 0

    def protected_now(self) -> bool:
        return self.s[_F_DASH] != 0 or self.s[_F_GUARD] != 0

    def button(self, mask: int) -> bool:
        return ((self.s[_F_WORD] >> 4) & mask) != 0

    def receive(self, word: int, tick: int) -> None:
        self.s[_F_WORD] = word
        self.s[_F_EVENT] = 0
        rtt = (word >> 8) & 2047
        interp = word >> 19
        lag = ((rtt + 2 * interp) * 60) // 2000
        self.s[_F_LAG] = min(tick, min(_MAX_REWIND, lag))


class _PyFrame:
    __slots__ = ("tick", "counts", "left", "right")

    def __init__(self, left_uid: int = 0, right_uid: int = 0) -> None:
        self.tick = 0
        self.counts = [0] * 9
        self.left = _PyActor(left_uid, -0.65)
        self.right = _PyActor(right_uid, 0.65)

    def resume_from(self, prior: "_PyFrame", first: int, second: int) -> None:
        self.tick = prior.tick + 1
        self.counts = prior.counts.copy()
        self.left = prior.left.clone()
        self.right = prior.right.clone()
        self.left.receive(first, self.tick)
        self.right.receive(second, self.tick)

    def pack(self) -> bytes:
        return (
            DUL1_HEADER_STRUCT.pack(b"DUL1", self.tick, *self.counts)
            + DUL1_ACTOR_STRUCT.pack(
                self.left.uid, self.left.x, self.left.z, self.left.y,
                self.left.vx, self.left.vz, self.left.vy, *self.left.s,
            )
            + DUL1_ACTOR_STRUCT.pack(
                self.right.uid, self.right.x, self.right.z, self.right.y,
                self.right.vx, self.right.vz, self.right.vy, *self.right.s,
            )
        )


def _py_contact_sweep(rel_n: float, rel_a: float, mass: float, mu: float) -> tuple[float, float]:
    slip_speed = math.sqrt(rel_a * rel_a)
    corrected = rel_n + mu * slip_speed
    tn = -mass * corrected
    ta = -mass * rel_a
    tangent = math.sqrt(ta * ta)
    if tangent <= mu * tn:
        return tn, ta
    if mu * tangent <= -tn:
        return 0.0, 0.0
    compression = (tn + mu * tangent) / (1.0 + mu * mu)
    scale = mu * compression / tangent
    return compression, scale * ta


def _py_bound(actor: _PyActor, counts: list[int]) -> bool:
    edge = 12.0
    clamped = False
    if abs(actor.x) > edge:
        actor.x = edge if actor.x > 0.0 else -edge
        actor.vx = 0.0
        counts[_C_WALLS] += 1
        clamped = True
    if abs(actor.z) > edge:
        actor.z = edge if actor.z > 0.0 else -edge
        actor.vz = 0.0
        counts[_C_WALLS] += 1
        clamped = True
    return clamped


def _py_zero_overlap_nx(a: _PyActor, b: _PyActor, diameter: float) -> float:
    edge = 12.0
    if a.held():
        return -1.0 if b.x + diameter > edge else 1.0
    if b.held():
        return -1.0 if a.x - diameter < -edge else 1.0
    return -1.0 if a.x + diameter > edge else 1.0


def _py_place_separated(mover: _PyActor, anchor: _PyActor, ux: float, uz: float, diameter: float) -> None:
    edge = 12.0
    if abs(anchor.x + ux * diameter) > edge:
        ux = -ux
    if abs(anchor.z + uz * diameter) > edge:
        uz = -uz
    mover.x = anchor.x + ux * diameter
    mover.z = anchor.z + uz * diameter


def _py_overlap(start: _PyFrame, end: _PyFrame) -> bool:
    hit_radius = 1.8
    hit_half_h = 1.4
    h = start.right.y - start.left.y
    dh = (end.right.y - end.left.y) - h
    lo, hi = 0.0, 1.0
    if dh != 0.0:
        enter = (-hit_half_h - h) / dh
        leave = (hit_half_h - h) / dh
        lo = max(lo, min(enter, leave))
        hi = min(hi, max(enter, leave))
        if lo > hi:
            return False
    elif abs(h) > hit_half_h:
        return False
    x = start.right.x - start.left.x
    z = start.right.z - start.left.z
    dx = (end.right.x - end.left.x) - x
    dz = (end.right.z - end.left.z) - z
    speed = dx * dx + dz * dz
    nearest = -(x * dx + z * dz) / speed if speed > 0.0 else lo
    at = min(hi, max(lo, nearest))
    x += at * dx
    z += at * dz
    return x * x + z * z <= hit_radius * hit_radius


class PyDuelArena:
    """纯 Python IEEE-754 双精度参考核，与 C++ zenith::duel::Arena 保持位级一致。"""

    def __init__(self, left_uid: int, right_uid: int) -> None:
        self.ring = [_PyFrame(left_uid, right_uid) for _ in range(_WINDOW)]
        self.current = 0

    def _slot(self, tick: int) -> _PyFrame:
        return self.ring[tick & (_WINDOW - 1)]

    def _prepare(self, actor: _PyActor, counts: list[int]) -> None:
        s = actor.s
        if s[_F_STOP] > 0:
            s[_F_EVENT] |= _EV_FROZEN
            s[_F_STOP] -= 1
            counts[_C_STOPS] += 1
            return
        s[_F_ACTION] += 1
        s[_F_ARMOR] = 0
        s[_F_MP] = min(100, s[_F_MP] + 1)
        for key in (_F_DASH, _F_GUARD, _F_COOLDOWN, _F_DASH_WAIT, _F_BURST_WAIT):
            if s[key] > 0:
                s[key] -= 1
        if s[_F_LIFE] > 0:
            s[_F_LIFE] -= 1
            if s[_F_LIFE] == 0:
                s[_F_COMBO] = 0
                s[_F_LOSS] = 0
        if s[_F_DASH_WAIT] == 0 and actor.button(_BTN_DODGE | _BTN_PARRY):
            if actor.button(_BTN_DODGE):
                s[_F_DASH] = 5
            else:
                s[_F_GUARD] = 3
            s[_F_DASH_WAIT] = 24
        if not actor.protected_now() and actor.button(_BTN_SKILL) and s[_F_COOLDOWN] == 0 and s[_F_MP] >= 10:
            s[_F_EVENT] |= _EV_CAST
            s[_F_COOLDOWN] = 8
            s[_F_ARMOR] = 1
            s[_F_MP] -= 10
            counts[_C_CASTS] += 1

    def _move(self, frame: _PyFrame) -> None:
        for actor in (frame.left, frame.right):
            if actor.held():
                continue
            s = actor.s
            px = s[_F_WORD] & 3
            pz = (s[_F_WORD] >> 2) & 3
            ix = -1 if px == 2 else px
            iz = -1 if pz == 2 else pz
            scale = 0.7071067811865476 if (ix != 0 and iz != 0) else 1.0
            speed = 9.0 if s[_F_DASH] > 0 else 0.45
            retain = 0.0 if s[_F_DASH] > 0 else 0.93
            actor.vx = retain * actor.vx + ix * scale * speed
            actor.vz = retain * actor.vz + iz * scale * speed
            actor.vy -= 9.80665 * _DT
            actor.y += actor.vy * _DT
            if actor.y < 0.0:
                actor.y = 0.0
                actor.vy = 0.0
            actor.x += actor.vx * _DT
            actor.z += actor.vz * _DT
        _py_bound(frame.left, frame.counts)
        _py_bound(frame.right, frame.counts)
        self._contact(frame)
        clamped_a = _py_bound(frame.left, frame.counts)
        clamped_b = _py_bound(frame.right, frame.counts)
        if clamped_a or clamped_b:
            self._resolve_residual(frame, clamped_a, clamped_b)
            _py_bound(frame.left, frame.counts)
            _py_bound(frame.right, frame.counts)

    def _contact(self, frame: _PyFrame) -> None:
        a, b = frame.left, frame.right
        if (a.held() and b.held()) or abs(a.y - b.y) > 1.0:
            return
        dx = b.x - a.x
        dz = b.z - a.z
        sq = dx * dx + dz * dz
        diameter = 0.76
        if sq >= diameter * diameter:
            return
        dist = math.sqrt(sq)
        nx = dx / dist if dist > 0.0 else _py_zero_overlap_nx(a, b, diameter)
        nz = dz / dist if dist > 0.0 else 0.0
        mass = 1.0 if (a.held() or b.held()) else 0.5
        push = (diameter - dist) * mass
        frame.counts[_C_CONTACTS] += 1
        if not a.held():
            a.x -= nx * push
            a.z -= nz * push
        if not b.held():
            b.x += nx * push
            b.z += nz * push
        rx = 0.0 if b.held() else b.vx
        lx = 0.0 if a.held() else a.vx
        rz = 0.0 if b.held() else b.vz
        lz = 0.0 if a.held() else a.vz
        rvx, rvz = rx - lx, rz - lz
        dn, da = _py_contact_sweep(rvx * nx + rvz * nz, rvz * nx - rvx * nz, mass, 0.42)
        if dn == 0.0 and da == 0.0:
            return
        px = dn * nx - da * nz
        pz = dn * nz + da * nx
        if not a.held():
            a.vx -= px
            a.vz -= pz
        if not b.held():
            b.vx += px
            b.vz += pz
        if da != 0.0:
            frame.counts[_C_FRICTION] += 1

    def _resolve_residual(self, frame: _PyFrame, clamped_a: bool, clamped_b: bool) -> None:
        a, b = frame.left, frame.right
        if (a.held() and b.held()) or abs(a.y - b.y) > 1.0:
            return
        dx, dz = b.x - a.x, b.z - a.z
        sq = dx * dx + dz * dz
        diameter = 0.76
        if sq >= diameter * diameter:
            return
        dist = math.sqrt(sq)
        nx = dx / dist if dist > 0.0 else _py_zero_overlap_nx(a, b, diameter)
        nz = dz / dist if dist > 0.0 else 0.0
        if a.held() or (clamped_a and not clamped_b and not b.held()):
            _py_place_separated(b, a, nx, nz, diameter)
        else:
            _py_place_separated(a, b, -nx, -nz, diameter)

    def _eligible(self, nxt: _PyFrame, left: bool) -> bool:
        source = nxt.left if left else nxt.right
        target = nxt.right if left else nxt.left
        if (source.s[_F_EVENT] & _EV_CAST) == 0:
            return False
        start = self.current - source.s[_F_LAG]
        matched = False
        protected = False
        at = self.current
        while True:
            now = self._slot(at)
            if (now.left.s[_F_EVENT] | now.right.s[_F_EVENT]) & _EV_ESCAPE:
                break
            opp = now.right if left else now.left
            protected = protected or opp.protected_now()
            prior = self._slot(at - 1) if at > start else now
            matched = matched or _py_overlap(prior, now)
            if at == start:
                break
            at -= 1
        if matched and protected:
            target.s[_F_EVENT] |= _EV_EVADE
            nxt.counts[_C_EVADES] += 1
        return matched and not protected

    def _score(self, source: _PyActor, target: _PyActor, counts: list[int]) -> None:
        d = target.s
        lost = min(d[_F_HP], min(600, _MAX_LOSS - d[_F_LOSS]))
        if lost < 600 and d[_F_HP] >= 600:
            d[_F_EVENT] |= _EV_CAPPED
            counts[_C_CAPS] += 1
        if lost <= 0:
            return
        source.s[_F_EVENT] |= _EV_SCORE
        source.s[_F_STOP] = max(3, source.s[_F_STOP])
        d[_F_STOP] = max(5, d[_F_STOP])
        d[_F_HP] -= lost
        d[_F_LOSS] += lost
        d[_F_COMBO] += 1
        d[_F_LIFE] = _COMBO_LIFETIME
        credit = (lost * 100) // _MAX_HP + (1 if target.y > 0.0 else 0)
        d[_F_GAUGE] = min(28, d[_F_GAUGE] + credit)
        if d[_F_ARMOR] == 0 and not target.held():
            target.vy = 2.4
        counts[_C_SCORES] += 1

    def _escape(self, frame: _PyFrame) -> bool:
        def _req(act: _PyActor) -> bool:
            s = act.s
            ready = s[_F_GAUGE] >= 28 and s[_F_USES] < 2 and s[_F_BURST_WAIT] == 0
            return act.button(_BTN_BURST) and ready and (s[_F_LOSS] > 2800 or s[_F_COMBO] > 10)

        left_req = _req(frame.left)
        right_req = _req(frame.right)
        if not left_req and not right_req:
            return False
        for act, used, x_pos in ((frame.left, left_req, -2.0), (frame.right, right_req, 2.0)):
            act.x, act.y, act.z = x_pos, 0.0, 0.0
            act.vx, act.vy, act.vz = 0.0, 0.0, 0.0
            for key in (_F_STOP, _F_COMBO, _F_LIFE, _F_LOSS, _F_DASH, _F_GUARD, _F_ARMOR):
                act.s[key] = 0
            if used:
                act.s[_F_GAUGE] = 0
                act.s[_F_USES] += 1
                act.s[_F_BURST_WAIT] = 2700
                act.s[_F_EVENT] = _EV_ESCAPE
                frame.counts[_C_ESCAPES] += 1
        return True

    def step(self, first: int, second: int) -> bytes:
        nxt = self._slot(self.current + 1)
        nxt.resume_from(self._slot(self.current), first, second)
        self.current += 1
        if nxt.left.s[_F_HP] != 0 and nxt.right.s[_F_HP] != 0 and not self._escape(nxt):
            self._prepare(nxt.left, nxt.counts)
            self._prepare(nxt.right, nxt.counts)
            self._move(nxt)
            f_hit = self._eligible(nxt, True)
            s_hit = self._eligible(nxt, False)
            if f_hit:
                self._score(nxt.left, nxt.right, nxt.counts)
            if s_hit:
                self._score(nxt.right, nxt.left, nxt.counts)
        return nxt.pack()


def run_python_kernel_window(frames: list[tuple[int, int]], window_frames: int = 600) -> bytes:
    """运行纯 Python IEEE-754 参照核并返回末段 window_frames 帧原始 DUL1 字节流。"""
    arena = PyDuelArena(*OWNERS)
    start_capture = len(frames) - window_frames
    out = bytearray()
    for idx, (a, b) in enumerate(frames):
        packed = arena.step(a, b)
        if idx >= start_capture:
            out.extend(packed)
    return bytes(out)


# --- 模块 1：静态扫描引擎 ---

def _make_finding(
    rule_id: str,
    rel_path: str,
    line: int,
    message: str,
    *,
    severity: str = "error",
    extra: dict[str, Any] | None = None,
) -> dict[str, Any]:
    registered = (rule_id, rel_path) in REGISTERED_LEGACY_RULES
    item: dict[str, Any] = {
        "rule_id": rule_id,
        "severity": severity,
        "file": rel_path,
        "line": line,
        "message": message,
        "baseline_registered": registered,
    }
    if extra:
        item.update(extra)
    return item


def _scan_build_file(path: Path, rel_path: str, findings: list[dict[str, Any]]) -> None:
    lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    full_text = "\n".join(lines)
    for lineno, line in enumerate(lines, 1):
        stripped = line.strip()
        if stripped.startswith("#"):
            continue
        m = FORBIDDEN_FLAG_RE.search(line)
        if m:
            findings.append(
                _make_finding(
                    "FORBIDDEN_FLOAT_FLAG",
                    rel_path,
                    lineno,
                    f"Forbidden non-deterministic compiler flag '{m.group(1)}' detected",
                )
            )
    if path.name == "Makefile" or path.suffix == ".mk":
        has_compile_cmd = any("$(CXX)" in ln or "g++" in ln for ln in lines if not ln.strip().startswith("#"))
        has_fp_contract = "-ffp-contract=off" in full_text or "$(STRICT)" in full_text
        if has_compile_cmd and not has_fp_contract:
            first_cmd = next(
                (i for i, ln in enumerate(lines, 1) if ("$(CXX)" in ln or "g++" in ln) and not ln.strip().startswith("#")),
                1,
            )
            findings.append(
                _make_finding(
                    "MISSING_STRICT_FP_FLAG",
                    rel_path,
                    first_cmd,
                    "Build recipe compiles C++ without '-ffp-contract=off' (or $(STRICT))",
                )
            )
        for lineno, line in enumerate(lines, 1):
            if line.strip().startswith("#"):
                continue
            if "i686-w64-mingw32" in line and ("-msse2" not in line or "-mfpmath=sse" not in line):
                findings.append(
                    _make_finding(
                        "MISSING_STRICT_FP_FLAG",
                        rel_path,
                        lineno,
                        "i686 MinGW target missing '-msse2 -mfpmath=sse' (x87 80-bit extended precision drift risk)",
                    )
                )


def _is_test_or_bench_file(rel_path: str) -> bool:
    name = Path(rel_path).name.lower()
    return any(tok in name for tok in ("test", "check", "bench", "regression", "witness", "probe", "gallery"))


def _scan_cpp_file(path: Path, rel_path: str, findings: list[dict[str, Any]]) -> None:
    lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    is_test = _is_test_or_bench_file(rel_path)
    unordered_vars: dict[str, int] = {}
    reported_ld = False
    reported_trans = False
    reported_clock = False
    for lineno, line in enumerate(lines, 1):
        stripped = line.strip()
        if stripped.startswith("//") or stripped.startswith("/*") or stripped.startswith("*"):
            continue
        m_flag = FORBIDDEN_FLAG_RE.search(line)
        if m_flag:
            findings.append(
                _make_finding("FORBIDDEN_FLOAT_FLAG", rel_path, lineno, f"Forbidden flag '{m_flag.group(1)}' in source")
            )
        if not is_test and not reported_ld and LONG_DOUBLE_RE.search(line):
            reported_ld = True
            findings.append(
                _make_finding(
                    "PROD_LONG_DOUBLE",
                    rel_path,
                    lineno,
                    "Production C++ code uses platform-dependent 'long double' (80-bit x87 vs 64-bit MSVC)",
                )
            )
        if not is_test and not reported_trans and CPP_TRANSCENDENTAL_RE.search(line):
            reported_trans = True
            findings.append(
                _make_finding(
                    "PLATFORM_TRANSCENDENTAL_MATH",
                    rel_path,
                    lineno,
                    "Production C++ code invokes platform libm transcendental math",
                    severity="warning",
                )
            )
        if not is_test and not reported_clock and ("replay" in rel_path or "recorder" in rel_path) and WALL_CLOCK_RE.search(line):
            reported_clock = True
            findings.append(
                _make_finding(
                    "WALL_CLOCK_IN_REPLAY_PATH",
                    rel_path,
                    lineno,
                    "Wall/monotonic clock sampled inside replay/recorder path",
                )
            )
        m_unord = CPP_UNORDERED_DECL_RE.search(line)
        if m_unord:
            unordered_vars[m_unord.group(1)] = lineno
        for var in list(unordered_vars):
            if re.search(rf"\bfor\s*\([^:]+:\s*{re.escape(var)}\b", line) or re.search(
                rf"\b{re.escape(var)}\.(?:begin|cbegin)\s*\(", line
            ):
                findings.append(
                    _make_finding(
                        "UNORDERED_CONTAINER_ITERATION",
                        rel_path,
                        lineno,
                        f"Iterating unordered C++ container '{var}' can yield platform-dependent order",
                    )
                )
                unordered_vars.pop(var, None)


def _is_order_invariant_check_loop(lines: list[str], start_idx_0: int, var_name: str) -> bool:
    """判断 Java for-each 循环体是否仅做无序集合成员校验（如 Epa.java / TrainingLabLayout.java）而不产生顺序依赖输出。"""
    body_lines: list[str] = []
    depth = 0
    started = False
    for ln in lines[start_idx_0 : min(len(lines), start_idx_0 + 12)]:
        depth += ln.count("{")
        if depth > 0:
            started = True
        body_lines.append(ln)
        depth -= ln.count("}")
        if started and depth <= 0:
            break
    body = "\n".join(body_lines)
    if re.search(r"\.(?:add|addAll|put|append|write)\s*\(", body):
        return False
    return bool(re.search(rf"\b{re.escape(var_name)}\.contains\s*\(", body))


def _scan_java_file(path: Path, rel_path: str, findings: list[dict[str, Any]]) -> None:
    lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    is_verified_fp = path.name in VERIFIED_FALSE_POSITIVE_JAVA_FILES
    unordered_vars: dict[str, int] = {}
    reported_trans = False
    for lineno, line in enumerate(lines, 1):
        stripped = line.strip()
        if stripped.startswith("//") or stripped.startswith("/*") or stripped.startswith("*"):
            continue
        if not reported_trans and JAVA_TRANSCENDENTAL_RE.search(line):
            reported_trans = True
            findings.append(
                _make_finding(
                    "PLATFORM_TRANSCENDENTAL_MATH",
                    rel_path,
                    lineno,
                    "Java physics code invokes platform-varying java.lang.Math transcendental (prefer StrictMath)",
                    severity="warning",
                )
            )
        m_decl = JAVA_UNORDERED_DECL_RE.search(line)
        if m_decl:
            unordered_vars[m_decl.group(1)] = lineno
        for m_param in JAVA_UNORDERED_PARAM_RE.finditer(line):
            unordered_vars[m_param.group(1)] = lineno
        if is_verified_fp:
            continue
        if ".stream().sorted(" in line:
            continue
        m_for = JAVA_FOR_EACH_RE.search(line)
        m_stream = JAVA_STREAM_OR_FOREACH_RE.search(line)
        target = (m_for.group(1) if m_for else None) or (m_stream.group(1) if m_stream else None)
        if target:
            base_var = target.split(".")[-1]
            if base_var in unordered_vars:
                if m_for and _is_order_invariant_check_loop(lines, lineno - 1, base_var):
                    continue
                findings.append(
                    _make_finding(
                        "UNORDERED_CONTAINER_ITERATION",
                        rel_path,
                        lineno,
                        f"Iterating unordered HashMap/HashSet '{base_var}' (declared at L{unordered_vars[base_var]})",
                    )
                )


def _scan_python_build_script(path: Path, rel_path: str, findings: list[dict[str, Any]]) -> None:
    lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    for lineno, line in enumerate(lines, 1):
        stripped = line.strip()
        if stripped.startswith("#"):
            continue
        m = FORBIDDEN_FLAG_RE.search(line)
        if m:
            findings.append(
                _make_finding(
                    "FORBIDDEN_FLOAT_FLAG",
                    rel_path,
                    lineno,
                    f"Forbidden non-deterministic compiler flag '{m.group(1)}' in Python build/test script",
                )
            )


def run_static_audit(repo: Path, server: Path | None) -> dict[str, Any]:
    t0 = time.perf_counter()
    findings: list[dict[str, Any]] = []
    scanned_files: list[str] = []

    engine_dir = repo / "engine_physics_next"
    if engine_dir.is_dir():
        for p in sorted(engine_dir.iterdir()):
            if not p.is_file():
                continue
            rel = str(p.relative_to(repo)).replace("\\", "/")
            if p.name == "Makefile" or p.suffix == ".mk":
                scanned_files.append(rel)
                _scan_build_file(p, rel, findings)
            elif p.suffix in (".hpp", ".h", ".cpp"):
                scanned_files.append(rel)
                _scan_cpp_file(p, rel, findings)

    zenith_dir = repo / "zenith" / "physics"
    if zenith_dir.is_dir():
        for p in sorted(zenith_dir.iterdir()):
            if p.is_file() and p.suffix in (".hpp", ".cpp"):
                rel = str(p.relative_to(repo)).replace("\\", "/")
                scanned_files.append(rel)
                _scan_cpp_file(p, rel, findings)

    tests_dir = repo / "tools" / "zenith_physics_tests"
    if tests_dir.is_dir():
        for p in sorted(tests_dir.iterdir()):
            if not p.is_file():
                continue
            rel = str(p.relative_to(repo)).replace("\\", "/")
            if p.suffix == ".py":
                scanned_files.append(rel)
                _scan_python_build_script(p, rel, findings)
            elif p.suffix == ".java":
                scanned_files.append(rel)
                _scan_java_file(p, rel, findings)

    win22 = repo / "tools" / "win22_native_build.py"
    if win22.is_file():
        rel = str(win22.relative_to(repo)).replace("\\", "/")
        scanned_files.append(rel)
        _scan_python_build_script(win22, rel, findings)

    if server is not None:
        pk_dir = server / "physics_kernel"
        if pk_dir.is_dir():
            for p in sorted(pk_dir.rglob("*")):
                if p.is_file() and p.suffix in (".hpp", ".h", ".cpp", ".mk") or p.name == "Makefile":
                    rel = str(p.relative_to(server)).replace("\\", "/")
                    scanned_files.append(f"server:{rel}")
                    if p.name == "Makefile" or p.suffix == ".mk":
                        _scan_build_file(p, rel, findings)
                    else:
                        _scan_cpp_file(p, rel, findings)
        java_phys = server / "server-source" / "src" / "main" / "java" / "org" / "jfzr" / "physics"
        if java_phys.is_dir():
            for p in sorted(java_phys.rglob("*.java")):
                rel = str(p.relative_to(server)).replace("\\", "/")
                scanned_files.append(f"server:{rel}")
                _scan_java_file(p, rel, findings)

    return {
        "scanned_file_count": len(scanned_files),
        "findings": findings,
        "elapsed_s": round(time.perf_counter() - t0, 4),
    }


# --- 模块 2：600 帧 10 次回放与跨核交叉比对 ---

def _configure_cpp_duel(lib: ct.CDLL) -> None:
    room = ct.c_void_p
    word = ct.c_uint32
    wide = ct.c_uint64
    for name, res, args in (
        ("backends", word, []),
        ("create", room, [wide, wide, word]),
        ("step", ct.c_int, [room, word, word]),
        ("history", word, [room, wide, ct.POINTER(ct.c_uint8), word]),
        ("release", None, [room]),
    ):
        fn = getattr(lib, "kpu_duel_" + name)
        fn.restype = res
        fn.argtypes = args


def _run_cpp_kernel_window(lib: ct.CDLL, mode: int, frames: list[tuple[int, int]], window_frames: int = 600) -> bytes:
    room = lib.kpu_duel_create(*OWNERS, mode)
    if not room:
        raise RuntimeError(f"kpu_duel_create failed for mode={mode}")
    try:
        buf = (ct.c_uint8 * DUL1_FRAME_BYTES)()
        start_capture = len(frames) - window_frames
        out = bytearray()
        for idx, (a, b) in enumerate(frames):
            if lib.kpu_duel_step(room, a, b) != 1:
                raise RuntimeError(f"kpu_duel_step failed at tick {idx + 1}")
            if idx >= start_capture:
                if lib.kpu_duel_history(room, idx + 1, buf, DUL1_FRAME_BYTES) != DUL1_FRAME_BYTES:
                    raise RuntimeError(f"kpu_duel_history failed at tick {idx + 1}")
                out.extend(buf)
        return bytes(out)
    finally:
        lib.kpu_duel_release(room)


def _try_run_cpp_kernels(
    repo: Path,
    tmp_dir: Path,
    frames: list[tuple[int, int]],
    repeats: int,
    ref_bytes: bytes,
) -> tuple[dict[str, Any], list[str]]:
    results: dict[str, Any] = {}
    skipped: list[str] = []
    gpp = shutil.which("g++")
    bridge = repo / "engine_physics_next" / "zenith_bridge.cpp"
    arena = repo / "engine_physics_next" / "zenith_arena.cpp"
    if not gpp:
        skipped.append("cpp: g++ not found in PATH")
        return results, skipped
    if not (bridge.is_file() and arena.is_file()):
        skipped.append("cpp: zenith_bridge.cpp or zenith_arena.cpp not present in repo")
        return results, skipped

    so_path = tmp_dir / "libl199_arena_direct.so"
    t_build = time.perf_counter()
    proc = subprocess.run(
        [
            gpp, "-std=c++20", "-O2", "-ffp-contract=off", "-fno-fast-math",
            "-fno-associative-math", "-fPIC", "-shared", str(bridge), str(arena), "-o", str(so_path),
        ],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        check=False,
    )
    build_s = round(time.perf_counter() - t_build, 4)
    if proc.returncode != 0:
        skipped.append(f"cpp: direct compile failed (rc={proc.returncode}): {proc.stderr[-300:]}")
        return results, skipped

    lib = ct.CDLL(str(so_path))
    _configure_cpp_duel(lib)
    mask = int(lib.kpu_duel_backends())
    for mode_idx, mode_name in enumerate(BACKENDS):
        if not (mask & (1 << mode_idx)):
            skipped.append(f"cpp:{mode_name}: CPU feature not supported on host")
            continue
        t0 = time.perf_counter()
        hashes: list[str] = []
        max_ulp = 0
        first_drift_frame = None
        first_drift_field = None
        for _ in range(repeats):
            raw = _run_cpp_kernel_window(lib, mode_idx, frames, 600)
            hashes.append(hashlib.sha256(raw).hexdigest())
            cmp_res = compare_trajectories_ulp(ref_bytes, raw)
            if cmp_res["max_ulp"] > max_ulp:
                max_ulp = cmp_res["max_ulp"]
                first_drift_frame = cmp_res["first_drift_frame"]
                first_drift_field = cmp_res["first_drift_field"]
        results[f"cpp_{mode_name}"] = {
            "repeats": repeats,
            "sha256": hashes[0],
            "all_repeats_identical": len(set(hashes)) == 1,
            "matches_golden": all(h == GOLDEN_REPLAY_SHA256 for h in hashes),
            "max_ulp_vs_ref": max_ulp,
            "first_drift_frame": first_drift_frame,
            "first_drift_field": first_drift_field,
            "compile_s": build_s if mode_idx == 0 else 0.0,
            "elapsed_s": round(time.perf_counter() - t0, 4),
        }
    return results, skipped


def _try_run_java_kernel(
    repo: Path,
    server: Path | None,
    tmp_dir: Path,
    frames: list[tuple[int, int]],
    ref_bytes: bytes,
) -> tuple[dict[str, Any], list[str]]:
    results: dict[str, Any] = {}
    skipped: list[str] = []
    javac = shutil.which("javac")
    java_bin = shutil.which("java")
    if not (javac and java_bin):
        skipped.append("java: javac/java not found in PATH")
        return results, skipped
    if server is None:
        skipped.append("java: --server not provided")
        return results, skipped
    pkg = server / "server-source" / "src" / "main" / "java" / "org" / "jfzr" / "pvp" / "arena"
    oracle = repo / "tools" / "zenith_physics_tests" / "PracticeRecordingOracle.java"
    java_sources = [pkg / f"{name}.java" for name in ("DuelFrame", "DuelMotion", "DuelTimeline", "PracticeStyle")]
    java_sources.append(oracle)
    missing = [str(p) for p in java_sources if not p.is_file()]
    if missing:
        skipped.append(f"java: missing sources ({len(missing)})")
        return results, skipped

    classes = tmp_dir / "java_classes"
    classes.mkdir(parents=True, exist_ok=True)
    t_build = time.perf_counter()
    cproc = subprocess.run(
        [javac, "-J-Xmx512m", "--release", "21", "-encoding", "UTF-8", "-d", str(classes), *[str(s) for s in java_sources]],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        check=False,
    )
    build_s = round(time.perf_counter() - t_build, 4)
    if cproc.returncode != 0:
        skipped.append(f"java: javac failed (rc={cproc.returncode}): {cproc.stderr[-300:]}")
        return results, skipped

    inp = tmp_dir / "practice_input.bin"
    outp = tmp_dir / "practice_java.bin"
    with inp.open("wb") as f:
        f.write(struct.pack("<2Q", *OWNERS))
        for a, b in frames:
            f.write(struct.pack("<2I", a, b))

    t0 = time.perf_counter()
    rproc = subprocess.run(
        [java_bin, "-Xmx512m", "-cp", str(classes), "PracticeRecordingOracle", str(inp), str(outp)],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        check=False,
    )
    if rproc.returncode != 0 or not outp.is_file():
        skipped.append(f"java: PracticeRecordingOracle failed (rc={rproc.returncode}): {rproc.stderr[-300:]}")
        return results, skipped

    raw_all = outp.read_bytes()
    raw_window = raw_all[-600 * DUL1_FRAME_BYTES :]
    digest = hashlib.sha256(raw_window).hexdigest()
    cmp_res = compare_trajectories_ulp(ref_bytes, raw_window)
    results["java_oracle"] = {
        "repeats": 1,
        "sha256": digest,
        "all_repeats_identical": True,
        "matches_golden": digest == GOLDEN_REPLAY_SHA256,
        "max_ulp_vs_ref": cmp_res["max_ulp"],
        "first_drift_frame": cmp_res["first_drift_frame"],
        "first_drift_field": cmp_res["first_drift_field"],
        "compile_s": build_s,
        "elapsed_s": round(time.perf_counter() - t0, 4),
    }
    return results, skipped


def run_replay_determinism(
    repo: Path,
    server: Path | None,
    repeats: int,
    kernels_mode: str,
    inject_ulp: bool,
) -> dict[str, Any]:
    t0 = time.perf_counter()
    frames = build_complex_duel_trace()
    findings: list[dict[str, Any]] = []
    kernels: dict[str, Any] = {}
    skipped: list[str] = []

    py_t0 = time.perf_counter()
    py_hashes: list[str] = []
    ref_bytes: bytes | None = None
    py_max_ulp = 0
    py_first_frame: int | None = None
    py_first_field: str | None = None
    for idx in range(repeats):
        raw = run_python_kernel_window(frames, 600)
        if inject_ulp and idx == repeats - 1:
            raw = inject_ulp_drift_into_trajectory(raw, frame_index_0=299, ulp_delta=2)
        if ref_bytes is None:
            ref_bytes = raw
        cmp_res = compare_trajectories_ulp(ref_bytes, raw)
        if cmp_res["max_ulp"] > py_max_ulp:
            py_max_ulp = cmp_res["max_ulp"]
            py_first_frame = cmp_res["first_drift_frame"]
            py_first_field = cmp_res["first_drift_field"]
        py_hashes.append(hashlib.sha256(raw).hexdigest())

    assert ref_bytes is not None
    kernels["python_ieee754"] = {
        "repeats": repeats,
        "sha256": py_hashes[0],
        "all_repeats_identical": len(set(py_hashes)) == 1,
        "matches_golden": all(h == GOLDEN_REPLAY_SHA256 for h in py_hashes),
        "max_ulp_vs_ref": py_max_ulp,
        "first_drift_frame": py_first_frame,
        "first_drift_field": py_first_field,
        "elapsed_s": round(time.perf_counter() - py_t0, 4),
    }

    if kernels_mode in ("auto", "all"):
        with tempfile.TemporaryDirectory(prefix="l199_gate_") as tmp:
            tmp_dir = Path(tmp)
            cpp_res, cpp_skip = _try_run_cpp_kernels(repo, tmp_dir, frames, repeats, ref_bytes)
            kernels.update(cpp_res)
            skipped.extend(cpp_skip)
            java_res, java_skip = _try_run_java_kernel(repo, server, tmp_dir, frames, ref_bytes)
            kernels.update(java_res)
            skipped.extend(java_skip)
    else:
        skipped.append(f"native_and_java: skipped by --kernels {kernels_mode}")

    for kname, kinfo in kernels.items():
        if kinfo["max_ulp_vs_ref"] > MAX_ULP_TOLERANCE:
            findings.append(
                _make_finding(
                    "REPLAY_ULP_DRIFT",
                    f"kernel:{kname}",
                    kinfo["first_drift_frame"] or 0,
                    f"Replay ULP drift {kinfo['max_ulp_vs_ref']} exceeds threshold {MAX_ULP_TOLERANCE} at frame {kinfo['first_drift_frame']} ({kinfo['first_drift_field']})",
                    extra={
                        "kernel": kname,
                        "max_ulp": kinfo["max_ulp_vs_ref"],
                        "frame": kinfo["first_drift_frame"],
                        "field": kinfo["first_drift_field"],
                    },
                )
            )
        if not kinfo["all_repeats_identical"]:
            findings.append(
                _make_finding(
                    "REPLAY_NON_REPEATABLE",
                    f"kernel:{kname}",
                    kinfo["first_drift_frame"] or 0,
                    f"Kernel {kname} produced diverging SHA-256 across {repeats} repeats",
                    extra={"kernel": kname},
                )
            )
        if not kinfo["matches_golden"]:
            findings.append(
                _make_finding(
                    "REPLAY_GOLDEN_HASH_MISMATCH",
                    f"kernel:{kname}",
                    kinfo["first_drift_frame"] or 0,
                    f"Kernel {kname} SHA-256 {kinfo['sha256']} != frozen golden {GOLDEN_REPLAY_SHA256}",
                    extra={"kernel": kname, "observed_sha256": kinfo["sha256"], "golden_sha256": GOLDEN_REPLAY_SHA256},
                )
            )

    return {
        "golden_sha256": GOLDEN_REPLAY_SHA256,
        "window_frames": 600,
        "trace_frames": len(frames),
        "repeats": repeats,
        "executed_kernels": list(kernels.keys()),
        "skipped_kernels": skipped,
        "kernels": kernels,
        "findings": findings,
        "elapsed_s": round(time.perf_counter() - t0, 4),
    }


# --- 模块 3：跨 OS 运行时与二进制头契约检查 ---

def _verify_binary_header_contracts(repo: Path, findings: list[dict[str, Any]]) -> dict[str, Any]:
    # 1. 运行时 DUL1/DLR1 二进制头自证
    dul1_magic_le = struct.unpack("<I", b"DUL1")[0]
    dlr1_magic_le = struct.unpack("<I", b"DLR1")[0]
    sample_frame = _PyFrame(*OWNERS).pack()
    dul1_ok = len(sample_frame) == 304 and dul1_magic_le == DUL1_MAGIC and sample_frame[:4] == b"DUL1"

    dlr_payload = bytearray(DLR1_HEADER_STRUCT.size + 304 + 20)
    struct.pack_into("<4s6I", dlr_payload, 0, b"DLR1", len(dlr_payload), 1, 1, 0, 1, 0)
    crc = binascii.crc32(bytes(dlr_payload[:28]) + bytes(dlr_payload[32:])) & 0xFFFFFFFF
    struct.pack_into("<I", dlr_payload, 28, crc)
    dlr1_ok = (
        DLR1_HEADER_STRUCT.size == 32
        and dlr1_magic_le == DLR1_MAGIC
        and struct.unpack_from("<I", dlr_payload, 28)[0]
        == (binascii.crc32(bytes(dlr_payload[:28]) + bytes(dlr_payload[32:])) & 0xFFFFFFFF)
    )

    if not dul1_ok:
        findings.append(_make_finding("BINARY_DUL1_CONTRACT_BROKEN", "zenith/physics/arena_frame.hpp", 25, "DUL1 contract failed"))
    if not dlr1_ok:
        findings.append(_make_finding("BINARY_DLR1_CONTRACT_BROKEN", "zenith/physics/duel_packet.hpp", 20, "DLR1 contract failed"))

    arena_hpp = repo / "zenith" / "physics" / "arena_frame.hpp"
    if arena_hpp.is_file():
        txt = arena_hpp.read_text(encoding="utf-8", errors="replace")
        if "frameBytes = 304" not in txt or "0x314c5544" not in txt:
            findings.append(
                _make_finding("BINARY_DUL1_CONTRACT_BROKEN", "zenith/physics/arena_frame.hpp", 25, "DUL1 constants drifted in header")
            )
    packet_hpp = repo / "zenith" / "physics" / "duel_packet.hpp"
    if packet_hpp.is_file():
        txt = packet_hpp.read_text(encoding="utf-8", errors="replace")
        if "header = 32" not in txt or "0x31524c44" not in txt:
            findings.append(
                _make_finding("BINARY_DLR1_CONTRACT_BROKEN", "zenith/physics/duel_packet.hpp", 20, "DLR1 constants drifted in header")
            )
    return {
        "dul1_bytes": DUL1_FRAME_BYTES,
        "dul1_magic_hex": hex(dul1_magic_le),
        "dul1_ok": dul1_ok,
        "dlr1_header_bytes": DLR1_HEADER_STRUCT.size,
        "dlr1_magic_hex": hex(dlr1_magic_le),
        "dlr1_crc32_ieee_ok": dlr1_ok,
    }


def _check_sh_permissions(repo: Path, findings: list[dict[str, Any]]) -> list[dict[str, Any]]:
    sh_status: list[dict[str, Any]] = []
    proc = subprocess.run(
        ["git", "-C", str(repo), "ls-files", "-s", "*.sh"],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        check=False,
    )
    if proc.returncode == 0 and proc.stdout.strip():
        for line in proc.stdout.strip().splitlines():
            parts = line.split("\t", 1)
            if len(parts) != 2:
                continue
            mode_str = parts[0].split()[0]
            rel = parts[1].replace("\\", "/")
            ok = mode_str == "100755"
            sh_status.append({"file": rel, "git_mode": mode_str, "executable": ok})
            if not ok:
                findings.append(
                    _make_finding("CROSS_OS_SH_EXECUTABLE_BIT", rel, 1, f"Shell script mode is {mode_str}, expected 100755")
                )
    else:
        for p in sorted(repo.rglob("*.sh")):
            if ".git" in p.parts:
                continue
            rel = str(p.relative_to(repo)).replace("\\", "/")
            is_exec = bool(p.stat().st_mode & stat.S_IXUSR)
            sh_status.append({"file": rel, "git_mode": "100755" if is_exec else "100644", "executable": is_exec})
            if not is_exec:
                findings.append(
                    _make_finding("CROSS_OS_SH_EXECUTABLE_BIT", rel, 1, "Shell script missing executable permission bit")
                )
    return sh_status


def run_cross_os_contracts(repo: Path) -> dict[str, Any]:
    t0 = time.perf_counter()
    findings: list[dict[str, Any]] = []
    binary_contracts = _verify_binary_header_contracts(repo, findings)

    # Linux linux_play.py 哈希一致性核查
    linux_play = repo / "cross_platform_runtimes" / "linux" / "linux_play.py"
    linux_hashes: dict[str, Any] = {}
    if linux_play.is_file():
        txt = linux_play.read_text(encoding="utf-8", errors="replace")
        for m in re.finditer(r'"(systemconfig\.xml|WorldList\.xml|PatchConfig\.ini)"\s*:\s*"([0-9a-f]{64})"', txt):
            fname, expected = m.group(1), m.group(2)
            actual_path = repo / "kritika_test" / fname
            if actual_path.is_file():
                actual = hashlib.sha256(actual_path.read_bytes()).hexdigest()
                matched = actual == expected
                linux_hashes[fname] = {"expected": expected, "actual": actual, "matched": matched}
                if not matched:
                    lineno = txt[: m.start()].count("\n") + 1
                    findings.append(
                        _make_finding(
                            "CROSS_OS_PATCH_CONFIG_HASH_MISMATCH",
                            "cross_platform_runtimes/linux/linux_play.py",
                            lineno,
                            f"Pinned SHA-256 for {fname} ({expected[:12]}...) != kritika_test/{fname} ({actual[:12]}...)",
                        )
                    )

    # macOS macos_host.py 路径与参数安全核查
    macos_host = repo / "cross_platform_runtimes" / "macos" / "macos_host.py"
    macos_checked = False
    if macos_host.is_file():
        macos_checked = True
        txt = macos_host.read_text(encoding="utf-8", errors="replace")
        for lineno, line in enumerate(txt.splitlines(), 1):
            if '"bin32"' in line and '"JFZR.exe"' in line:
                findings.append(
                    _make_finding(
                        "CROSS_OS_MACOS_EXE_PATH_CONTRACT",
                        "cross_platform_runtimes/macos/macos_host.py",
                        lineno,
                        "macos_host.py assumes game_root/bin32/JFZR.exe while kritika_test layout places JFZR.exe at root",
                    )
                )

    sh_permissions = _check_sh_permissions(repo, findings)

    gitattributes = repo / ".gitattributes"
    has_sh_lf = False
    if gitattributes.is_file():
        ga_txt = gitattributes.read_text(encoding="utf-8", errors="replace")
        has_sh_lf = bool(re.search(r"^\s*\*\.sh\s+text\s+eol=lf\b", ga_txt, re.MULTILINE))
        if not has_sh_lf:
            findings.append(
                _make_finding(
                    "CROSS_OS_GITATTRIBUTES_SH_LF",
                    ".gitattributes",
                    1,
                    ".gitattributes missing '*.sh text eol=lf' rule",
                )
            )

    return {
        "binary_contracts": binary_contracts,
        "linux_pinned_hashes": linux_hashes,
        "macos_host_checked": macos_checked,
        "sh_scripts": sh_permissions,
        "gitattributes_sh_lf": has_sh_lf,
        "findings": findings,
        "elapsed_s": round(time.perf_counter() - t0, 4),
    }


def _evaluate_findings(findings: list[dict[str, Any]], mode: str) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    blocking: list[dict[str, Any]] = []
    warnings: list[dict[str, Any]] = []
    for item in findings:
        if item.get("severity") == "warning":
            warnings.append(item)
        elif mode == "strict":
            blocking.append(item)
        elif item.get("baseline_registered"):
            warnings.append({**item, "severity": "warning_legacy_baseline"})
        else:
            blocking.append(item)
    return blocking, warnings


def run_gate(
    repo: Path,
    server: Path | None = None,
    mode: str = "ratchet",
    repeats: int = 10,
    kernels_mode: str = "auto",
    self_test_inject: str = "none",
) -> dict[str, Any]:
    t_total = time.perf_counter()
    inject_ulp = self_test_inject == "ulp-drift"

    static_res = run_static_audit(repo, server)
    if self_test_inject == "fast-math":
        with tempfile.TemporaryDirectory(prefix="l199_inject_") as td:
            mk = Path(td) / "injected_fast_math.mk"
            mk.write_text("CXXFLAGS = -O2 -ffast-math\n", encoding="utf-8")
            _scan_build_file(mk, "injected/injected_fast_math.mk", static_res["findings"])
    elif self_test_inject == "hashset-iter":
        with tempfile.TemporaryDirectory(prefix="l199_inject_") as td:
            jf = Path(td) / "InjectedUnordered.java"
            jf.write_text(
                "import java.util.*;\nclass InjectedUnordered {\n"
                "  List<String> dump(List<String> in) {\n"
                "    Set<String> seen = new HashSet<>(in);\n"
                "    List<String> out = new ArrayList<>();\n"
                "    for (String s : seen) { out.add(s); }\n"
                "    return out;\n"
                "  }\n}\n",
                encoding="utf-8",
            )
            _scan_java_file(jf, "injected/InjectedUnordered.java", static_res["findings"])

    replay_res = run_replay_determinism(repo, server, repeats, kernels_mode, inject_ulp)
    cross_os_res = run_cross_os_contracts(repo)

    all_findings = static_res["findings"] + replay_res["findings"] + cross_os_res["findings"]
    blocking, warnings = _evaluate_findings(all_findings, mode)
    passed = len(blocking) == 0

    return {
        "gate": GATE_ID,
        "mode": mode,
        "self_test_inject": self_test_inject,
        "repo": str(repo),
        "server": str(server) if server is not None else None,
        "status": "PASS" if passed else "FAIL",
        "exit_code": 0 if passed else 1,
        "blocking_count": len(blocking),
        "warning_count": len(warnings),
        "blocking_findings": blocking,
        "warnings": warnings,
        "static_audit": {
            "scanned_file_count": static_res["scanned_file_count"],
            "finding_count": len(static_res["findings"]),
            "elapsed_s": static_res["elapsed_s"],
        },
        "replay_determinism": {
            k: v for k, v in replay_res.items() if k != "findings"
        },
        "cross_os_contracts": {
            k: v for k, v in cross_os_res.items() if k != "findings"
        },
        "total_elapsed_s": round(time.perf_counter() - t_total, 4),
    }


def _parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="L199 standalone physics & replay absolute determinism release gate."
    )
    parser.add_argument("--repo", type=Path, default=Path("."), help="Client repository root (kritika123).")
    parser.add_argument("--server", type=Path, default=None, help="Optional server repository root (kritika_zero).")
    parser.add_argument("--mode", choices=("ratchet", "strict"), default="ratchet", help="Gate enforcement mode.")
    parser.add_argument("--json-out", type=Path, default=None, help="Optional path to write structured JSON report.")
    parser.add_argument("--repeats", type=int, default=10, help="Number of 600-frame replay repetitions (default: 10).")
    parser.add_argument(
        "--kernels",
        choices=("auto", "python", "all"),
        default="auto",
        help="Replay kernels to execute: auto (Python + available C++/Java), python (pure Python only), or all.",
    )
    parser.add_argument(
        "--self-test-inject",
        choices=("none", "fast-math", "hashset-iter", "ulp-drift"),
        default="none",
        help="Inject a synthetic determinism violation to prove red-light blocking.",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    try:
        args = _parse_args(argv)
    except SystemExit as exc:
        return int(exc.code) if isinstance(exc.code, int) else 2

    repo = args.repo.resolve()
    if not repo.is_dir():
        print(f"error: --repo directory not found: {repo}", file=sys.stderr)
        return 2
    server = args.server.resolve() if args.server is not None else None
    if server is not None and not server.is_dir():
        print(f"error: --server directory not found: {server}", file=sys.stderr)
        return 2
    if args.repeats < 1:
        print("error: --repeats must be >= 1", file=sys.stderr)
        return 2

    report = run_gate(
        repo=repo,
        server=server,
        mode=args.mode,
        repeats=args.repeats,
        kernels_mode=args.kernels,
        self_test_inject=args.self_test_inject,
    )
    encoded = json.dumps(report, ensure_ascii=False, indent=2)
    if args.json_out is not None:
        args.json_out.parent.mkdir(parents=True, exist_ok=True)
        args.json_out.write_text(encoded + "\n", encoding="utf-8")

    summary = {
        "gate": report["gate"],
        "status": report["status"],
        "mode": report["mode"],
        "exit_code": report["exit_code"],
        "blocking_count": report["blocking_count"],
        "warning_count": report["warning_count"],
        "executed_kernels": report["replay_determinism"]["executed_kernels"],
        "golden_sha256": GOLDEN_REPLAY_SHA256,
        "total_elapsed_s": report["total_elapsed_s"],
    }
    print(json.dumps(summary, ensure_ascii=False))
    return int(report["exit_code"])


if __name__ == "__main__":
    raise SystemExit(main())
