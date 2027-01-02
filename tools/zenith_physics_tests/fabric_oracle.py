# 【模块职责】将独立的连续净空检验、原始姿态、时序对照和真实房间逐帧比较组合成可复算证据。
# 【上游入口与下游输出】fabric_check 给出已核源的骨骼标记和原生库；各片段仅记录统计与完整状态散列。
# 【线程模型与不变量】每次只读取当前片段，初始帧和首至末的每个微步均参与检查；包括挂点和恢复帧。
# 【安全修改指南（供人类与轻量 AI 阅读）】净空以相同共旋运动模型为前提，不能推断胶囊外皮肤或三角面净空。
from collections import Counter
import ctypes as ct
import hashlib
import math

import numpy as np

import zenith_physics_cloth as cloth
from zenith_physics_capture import LANDMARKS, capture, joints, payload, require, selected


RATES = (30, 60, 120, 144, 240)
OWNERS = ("F_Lolita", "F_Rogue", "M_Warrior")
METRICS = ("stretch", "shear", "bend", "twist")


class Report(ct.Structure):
    _fields_ = [
        ("queries", cloth.Wide), ("discarded", cloth.Wide), ("polynomial", cloth.Wide),
        ("splits", cloth.Wide), ("intersections", cloth.Wide), ("undecided", cloth.Wide),
        ("minimum", cloth.Real), ("landmarks", cloth.Real), ("rotation", cloth.Real),
    ]

    def values(self):
        data = {key: getattr(self, key) for key, _ in self._fields_}
        if not self.polynomial:
            data["minimum"] = None
        return data


def load(path):
    skeletons, clips = selected(path, OWNERS)
    require(set(skeletons) == set(OWNERS) and len(clips) == 179, "expected all three rigs and all clips")
    bones = {key: joints(payload(path.parent, row)) for key, row in skeletons.items()}
    hashes = {key: row["sha256"] for key, row in skeletons.items()}
    return bones, clips, hashes


def signatures(native, oracle):
    cloth.configure(native)
    pose = ct.POINTER(cloth.Pose)
    frame = ct.POINTER(cloth.Snapshot)
    handle = ct.c_void_p
    native.kpu_create.argtypes = [cloth.Word]
    native.kpu_create.restype = handle
    native.kpu_release.argtypes = [handle]
    native.kpu_release.restype = None
    native.kpu_live.argtypes = []
    native.kpu_live.restype = ct.c_int
    native.kpu_step.argtypes = [handle]
    native.kpu_valid.argtypes = [handle]
    native.kpu_metric.argtypes = [handle, ct.c_int]
    native.kpu_metric.restype = cloth.Wide
    native.kpu_snapshot.argtypes = [handle, handle, ct.c_size_t]
    native.kpu_snapshot.restype = ct.c_size_t
    native.kpu_room_bind_fabric.argtypes = [handle, pose]
    native.kpu_room_drive_fabric.argtypes = [handle, pose, cloth.Word]
    native.kpu_room_read_fabric.argtypes = [handle, frame, cloth.Word]
    oracle.fabric_audit.argtypes = [frame, frame, pose, ct.POINTER(Report)]
    oracle.fabric_audit.restype = ct.c_int
    oracle.fabric_audit_strict.argtypes = [frame, frame, pose, frame, ct.POINTER(Report)]
    oracle.fabric_audit_strict.restype = ct.c_int
    oracle.fabric_control.argtypes = [cloth.Word]
    oracle.fabric_control.restype = ct.c_int


def source_error(path, row, skeleton, poses):
    labels, world, summary = capture(payload(path.parent, row), skeleton)
    require(summary["fps"] == 30, "unexpected source cadence")
    order = [labels.index("Bip01 " + name) for name in LANDMARKS]
    actual = np.frombuffer(poses, dtype=np.float64).reshape((-1, 64))
    points = actual[::8, :60].reshape((-1, 20, 3))
    reference = world[:, order][:, :, :3, 3]
    require(points.shape == reference.shape, "dropped source frame")
    return float(np.abs(points - reference).max())


def hanging(frame):
    # 在刚体共旋下根、梢间三维弦长不变；不以翻转时接近零的世界竖直投影作相对误差分母。
    xy = np.frombuffer(frame.xyz, dtype=np.float64).reshape((-1, 3))
    cape = np.linalg.norm(xy[110:120] - xy[:10], axis=1)
    rods = np.linalg.norm(xy[127::8] - xy[120::8], axis=1)
    return np.concatenate((cape, rods))


def cadence(ticks, rate):
    frames = (ticks * rate + 239) // 240
    return tuple(min(ticks, f * 240 // rate) for f in range(1, frames + 1))


def reference(native, oracle, poses, rates):
    report = Report(minimum=math.inf)
    actor = native.kpu_fabric_create(poses[0])
    require(actor, "binding rejected")
    ticks = len(poses) - 1
    expected = {r: set(cadence(ticks, r)) for r in rates}
    traces = {r: hashlib.sha256() for r in rates}
    peaks = {key: 0. for key in METRICS}
    try:
        first = cloth.read(native, actor)
        previous = first
        for tick in range(len(poses)):
            if tick:
                success = native.kpu_fabric_advance(actor, poses[tick], 1)
                require(success == 1, f"step {tick} rejected, status {success}")
            now = cloth.read(native, actor)
            require(now.tick == tick, "incorrect physical clock")
            status = oracle.fabric_audit_strict(previous, now, poses[tick], None, report)
            require(status == 1, f"oracle rejected state {tick}, status {status}")
            value = bytes(now)
            for rate, times in expected.items():
                if tick in times:
                    traces[rate].update(value)
            for key in METRICS:
                strain = getattr(now, key)
                require(math.isfinite(strain), "nonfinite material strain")
                peaks[key] = max(peaks[key], strain)
            previous = now
        require(report.queries == len(poses) * 168 * 14, "missing vertex or cage")
        require(report.discarded + report.polynomial == report.queries, "incorrect coverage")
        return first, previous, traces, peaks, report.values()
    finally:
        native.kpu_fabric_release(actor)


def compare(native, poses, rates, traces, final):
    peak = 0.
    compared = Counter()
    changes = Counter()
    expected = hanging(final)
    for rate in rates:
        actor = native.kpu_fabric_create(poses[0])
        require(actor, "fresh actor not created")
        try:
            schedule, digest = cloth.render(native, actor, poses, rate)
            actual = cloth.read(native, actor)
            require(tuple(np.cumsum(schedule)) == cadence(len(poses) - 1, rate), "wrong render cadence")
            require(digest == traces[rate].hexdigest(), "state differed at a scheduled snapshot")
            require(bytes(actual) == bytes(final), "terminal divergence")
            error = np.abs(hanging(actual) - expected) / np.maximum(1.e-12, expected)
            peak = max(peak, float(np.max(error)))
            compared[str(rate)] += len(schedule)
            changes.update(schedule)
        finally:
            native.kpu_fabric_release(actor)
    return dict(cadence_bit_exact=True, hanging_relative=peak, compared=compared, batches=changes)


def episode(native, oracle, poses, rates=RATES):
    first, last, traces, peaks, validation = reference(native, oracle, poses, rates)
    comparison = compare(native, poses, rates, traces, last)
    return dict(
        start_digest=hashlib.sha256(bytes(first)).hexdigest(),
        end_digest=hashlib.sha256(bytes(last)).hexdigest(),
        route_digest=traces[240].hexdigest(), microsteps=last.tick,
        projections=last.corrections, anchor_projection_passes=last.anchor_adjustments,
        local_recoveries=last.recoveries, strain_max=peaks, validation=validation, cadence=comparison,
        max_chord_m=float(np.max(hanging(last))), min_chord_m=float(np.min(hanging(last))),
    )


def bad_pair(poses):
    invalid = (cloth.Pose * 2)(poses[1], poses[2])
    invalid[1].landmarks[12][1] = math.nan
    return invalid


def _clone_frame(frame):
    return cloth.Snapshot.from_buffer_copy(bytes(frame))


def _strict_radius_rejection(oracle, initial, pose):
    for nonfinite in (math.nan, math.inf, -math.inf):
        rad_nf = _clone_frame(initial)
        rad_nf.tubes[0][6] = nonfinite
        require(oracle.fabric_audit_strict(initial, rad_nf, pose, None, Report(minimum=math.inf)) == -2,
                "nonfinite radius accepted")
    for bad_radius in (0.0, -0.05):
        old_bad = _clone_frame(initial)
        now_bad = _clone_frame(initial)
        old_bad.tubes[0][6] = bad_radius
        now_bad.tubes[0][6] = bad_radius
        require(oracle.fabric_audit_strict(old_bad, now_bad, pose, None, Report(minimum=math.inf)) == -3,
                "nonpositive radius accepted (no ref)")
        require(oracle.fabric_audit_strict(old_bad, now_bad, pose, now_bad, Report(minimum=math.inf)) == -3,
                "nonpositive radius accepted (self ref)")
    mismatch = _clone_frame(initial)
    mismatch.tubes[0][6] = initial.tubes[0][6] * 1.5
    require(oracle.fabric_audit_strict(initial, mismatch, pose, None, Report(minimum=math.inf)) == -3,
            "mismatched radius accepted (no ref)")
    require(oracle.fabric_audit_strict(initial, mismatch, pose, mismatch, Report(minimum=math.inf)) == -3,
            "mismatched radius accepted (self ref)")
    return 9


def _strict_rejection(oracle, initial, pose):
    require(oracle.fabric_audit_strict(initial, initial, pose, initial, Report(minimum=math.inf)) == 1,
            "strict baseline failed")
    require(oracle.fabric_audit_strict(initial, initial, pose, None, Report(minimum=math.inf)) == 1,
            "strict no-ref baseline failed")
    # 1-ULP 篡改负对照：origin/basis/tubes 传 reference=None，xyz/directors 传 reference=initial。
    for field, index, ref in (
        ("origin", (0,), None), ("basis", (0, 0), None), ("tubes", (0, 0), None),
        ("xyz", (17, 0), initial), ("directors", (0, 0), initial),
    ):
        mutated = _clone_frame(initial)
        target = getattr(mutated, field)
        if len(index) == 1:
            target[index[0]] = math.nextafter(target[index[0]], math.inf)
        else:
            target[index[0]][index[1]] = math.nextafter(target[index[0]][index[1]], math.inf)
        require(oracle.fabric_audit_strict(initial, mutated, pose, ref, Report(minimum=math.inf)) < 0,
                f"1-ULP strict tamper missed: {field}")
    for bad in (math.inf, -math.inf):
        inf_frame = _clone_frame(initial)
        inf_frame.basis[0][0] = bad
        require(oracle.fabric_audit_strict(initial, inf_frame, pose, inf_frame, Report(minimum=math.inf)) == -2,
                "nonfinite strict basis accepted")
    for args in (
        (None, initial, pose, initial, Report(minimum=math.inf)),
        (initial, None, pose, initial, Report(minimum=math.inf)),
        (initial, initial, None, initial, Report(minimum=math.inf)),
        (initial, initial, pose, initial, None),
    ):
        require(oracle.fabric_audit_strict(*args) == -1, "nullptr strict input accepted")
    radius_count = _strict_radius_rejection(oracle, initial, pose)
    return dict(strict_ulp=5, strict_inf=2, strict_nullptr=4, strict_radius=radius_count)


def rejection(native, oracle, poses):
    invalid = bad_pair(poses)
    require(not native.kpu_fabric_create(invalid[1]), "nonfinite creation")
    actor = native.kpu_fabric_create(poses[0])
    require(actor, "valid actor rejected")
    try:
        initial = cloth.read(native, actor)
        for when, rate in ((1, 29), (1, 241), (12, 30), (240 * 86400 + 1, 240)):
            require(native.kpu_fabric_due(actor, when, rate) < 0, "invalid clock accepted")
        for source, count in ((invalid, 2), (None, 1), (poses, 0), (poses, 9)):
            require(native.kpu_fabric_advance(actor, source, count) < 0, "invalid batch")
        require(bytes(initial) == bytes(cloth.read(native, actor)), "partial batch committed")
        require(not native.kpu_fabric_read(actor, initial, ct.sizeof(initial) - 1), "short buffer")
        perturbed = _clone_frame(initial)
        perturbed.xyz[110][0] += 1.e-3
        base_chord = hanging(initial)
        pert_rel = np.abs(hanging(perturbed) - base_chord) / np.maximum(1.e-12, base_chord)
        require(float(np.max(pert_rel)) > 0.0, "hanging metric insensitive to perturbation")
        inside = _clone_frame(initial)
        inside.xyz[17][:] = poses[0].landmarks[5][:]
        control = Report(minimum=math.inf)
        require(oracle.fabric_audit(initial, inside, poses[0], control) == 1, "invalid injected state")
        require(control.intersections > 0, "deliberate vertex overlap missed")
        inside.xyz[17][0] = math.nan
        require(oracle.fabric_audit(initial, inside, poses[0], Report(minimum=math.inf)) < 0, "nonfinite oracle input")
        strict_counts = _strict_rejection(oracle, initial, poses[0])
        for seed in range(1, 10001):
            require(oracle.fabric_control(seed) == 1, f"interior-only sweep control {seed} failed")
        return dict(injected_overlaps=control.intersections, crossing_seeds=10000, near_clear=10000,
                    creation=1, malformed_batches=4, invalid_clock=4, oracle_invalid=1, short_buffer=1,
                    hanging_sensitivity=1, **strict_counts)
    finally:
        native.kpu_fabric_release(actor)


def room_prefix(native, world, poses):
    size = native.kpu_snapshot(world, None, 0)
    require(native.kpu_room_bind_fabric(world, poses[0]), "room binding rejected")
    require(not native.kpu_room_bind_fabric(world, poses[0]), "duplicate binding")
    require(not native.kpu_step(world), "room accepted missing samples")
    require(not native.kpu_room_drive_fabric(world, bad_pair(poses), 2), "nonfinite pair accepted")
    require(not native.kpu_room_drive_fabric(world, poses, 1), "room accepted partial pair")
    require(native.kpu_metric(world, 0) == 0, "bad input advanced room")
    extra = native.kpu_snapshot(world, None, 0) - size
    require(extra > 0, "garment absent from room snapshot")
    return extra


def coupled(native, poses):
    world = native.kpu_create(17)
    actor = native.kpu_fabric_create(poses[0])
    require(world and actor, "room setup failed")
    try:
        appended = room_prefix(native, world, poses)
        digest = hashlib.sha256()
        state = cloth.Snapshot()
        ticks = (len(poses) - 1) // 2
        for index in range(ticks):
            start = 1 + index * 2
            pair = (cloth.Pose * 2)(poses[start], poses[start + 1])
            require(native.kpu_room_drive_fabric(world, pair, 2), "room queue rejected")
            require(not native.kpu_room_drive_fabric(world, pair, 2), "room queue overwritten")
            require(native.kpu_step(world) and native.kpu_valid(world), "room step failed")
            require(native.kpu_metric(world, 0) == index + 1, "room time drift")
            require(native.kpu_room_read_fabric(world, state, ct.sizeof(state)), "room state missing")
            require(native.kpu_fabric_advance(actor, pair, 2) == 1, "separate time drift")
            require(bytes(state) == bytes(cloth.read(native, actor)), "room actor divergence")
            digest.update(bytes(state))
        return dict(room_ticks=ticks, microsteps=2 * ticks, sha256=digest.hexdigest(), snapshot_tail=appended)
    finally:
        native.kpu_fabric_release(actor)
        native.kpu_release(world)
