# 【模块职责】以独立标记坐标核对自有步态工坊的脚跟、匹配帧及 C² 过渡。
# 【上游入口与下游输出】两段获准的本地 TRC 进入正式原生索引，逐级给出几何与选帧回执。
# 【线程模型与不变量】保留录制帧号和左右髋方向；合成压力样本不冒充真人采集。
# 【安全修改指南】更改坐标基底时同时验证原方向及其镜像，不能只对照画面。
"""【职责】一次比较真实独立步行的全部有效查询、C²边界及受控大样本的主机耗时，不据此宣称真机通过。"""

import argparse
from collections import Counter
import ctypes as C
import json
from pathlib import Path
import time
import numpy as np
from common.p18_motion_features import Clip, raw_trc
from common.p18_motion_match import Choice, FP, Index
from common.p18_motion_room import Room, view

D = C.c_double


def percent(values):
    return {
        k: float(n)
        for k, n in zip(
            ("p50", "p95", "p99", "max"),
            np.percentile(values, [50, 95, 99, 100]),
            strict=True,
        )
    }


def latency(index, queries):
    out = Choice()
    ptr = [np.ascontiguousarray(row, dtype="f4").ctypes.data_as(FP) for row in queries]
    start = time.perf_counter_ns
    duration = []
    visits = []
    choose = index.lib.p18_mm_choose
    for p in ptr:
        t = start()
        rc = choose(index.index, 1, p, C.byref(out))
        dt = start() - t
        if rc != 1:
            raise AssertionError("query failed")
        duration.append(dt / 1000)
        visits.append(out.visited)
    return {
        "call_us_including_python_ctypes": percent(duration),
        "visited_nodes": percent(visits),
        "N": len(ptr),
    }


def oracle(idx, queries):
    x = idx.features.astype("f8") / idx.scale.astype("f8")
    errors = []
    unique = set()
    key = np.array(idx.keys)
    for q in queries:
        expected = np.sum((x - q.astype("f8") / idx.scale.astype("f8")) ** 2, axis=1)
        ix = np.lexsort((key[:, 1], key[:, 0], expected))[0]
        result = idx.choose(1, q)
        actual = (result["clip"], result["frame"])
        if actual != idx.keys[ix]:
            raise AssertionError("nearest source row differs from exhaustive NumPy")
        errors.append(abs(result["cost"] - float(expected[ix])))
        unique.add(actual)
    return {
        "queries": len(queries),
        "unique_selected_frames": len(unique),
        "max_squared_cost_error": max(errors),
    }


def boundary(room):
    lib = room.lib
    value = Choice(77, 88, 1.25, 99)
    before = bytes(value)
    assert (
        lib.p18_mm_choose(None, 2, None, C.byref(value)) == 0 and bytes(value) == before
    )
    assert (
        lib.p18_mm_choose(None, 0, None, C.byref(value)) == 0 and bytes(value) == before
    )
    bad = np.zeros(18, dtype="f4")
    bad[5] = np.nan
    assert (
        lib.p18_mm_choose(room.index.index, 1, bad.ctypes.data_as(FP), C.byref(value))
        == -1
        and bytes(value) == before
    )
    return dict(
        combat_and_unknown_output_bytes_preserved=len(before),
        rejected_nonfinite=True,
        original_game_timeline_observed=False,
    )


def polynomial(lib):
    rng = np.random.default_rng(132)
    N = 64
    peak = 0.0
    end = 0.0
    start_error = 0.0
    up = 0.0
    seconds = []
    for _ in range(N):
        t = float(rng.uniform(0.08, 0.22))
        sgn = float(rng.choice([-1, 1]))
        b0, b1, b2 = np.sort(rng.uniform(0.007, 0.45, 3))[::-1] * sgn
        x = b0
        v = 5 * (b1 - b0) / t
        a = 20 * (b2 - 2 * b1 + b0) / t**2
        coeff = (D * 6)()
        assert lib.p18_mm_curve(x, v, a, t, coeff) == 1
        pva = (D * 3)()
        assert lib.p18_mm_sample(coeff, t, 0, pva) == 1
        start_error = max(start_error, max(abs(np.array(pva) - [x, v, a])))
        poly = np.polynomial.Polynomial(list(coeff), domain=[0, t], window=[0, 1])
        end = max(end, max(abs(poly.deriv(k)(t)) for k in (0, 1, 2)))
        vals = []
        for ti in np.linspace(0, t, 41):
            assert lib.p18_mm_sample(coeff, t, ti, pva) == 1
            peak = max(peak, abs(pva[0] - poly(ti)))
            vals.append(sgn * pva[0])
        up = max(up, max(np.diff(vals)))
        seconds.append(t)
    reject = (D * 6)(*([1.25] * 6))
    before = bytes(reject)
    assert lib.p18_mm_curve(0.4, +0.2, 0, 0.1, reject) == 0 and bytes(reject) == before
    assert start_error < 1e-10 and end < 1e-8 and peak < 1e-10 and up < 1e-12
    return dict(
        valid_cases=N,
        observation_samples=N * 41,
        max_start_pva_error=start_error,
        max_end_pva_residual_independent_polynomial=end,
        max_position_error=peak,
        max_reverse_step=up,
        incompatible_velocity_deferred=True,
        duration_range_s=[min(seconds), max(seconds)],
    )


def lean(lib):
    allowed = (1 / 24, 1 / 30, 1 / 60, 1 / 120)
    actual = []
    for dt in allowed:
        state = (D * 2)(0, 0)
        seen = []
        for _ in range(round(1.5 / dt)):
            assert lib.p18_mm_lean(dt, 4.0, 0.10, state) == 1
            seen.append(float(state[0]))
        assert max(seen) <= 0.100000001 and min(np.diff(seen)) >= -1e-14
        actual.append(
            dict(
                hz=round(1 / dt),
                settled_error_rad=abs(state[0] - 0.10),
                peak_rad=max(seen),
            )
        )
    return actual


def stress(lib, base):
    rng = np.random.default_rng(502)
    # Separate controlled expansion, not 8192 original source poses.
    data = np.resize(base.feature, (8192, 18)) + rng.normal(0, 0.025, (8192, 18))
    clip = Clip(np.arange(8192, dtype="u4"), data.astype("f4"), None, {})
    ix = Index(lib, [clip])
    try:
        q = (data[::64] + rng.normal(0, 0.017, (128, 18))).astype("f4")
        return {
            "synthetic_rows": 8192,
            "oracle": oracle(ix, q[::8]),
            "timing": latency(ix, q),
        }
    finally:
        ix.close()



def multi_clip_order(lib):
    first = np.arange(18, dtype="f4")
    second = first + 0.25
    left = Clip(np.array([19, 21, 24], dtype="u4"), np.array([first, second, first]), None, {})
    right = Clip(np.array([3, 7], dtype="u4"), np.array([first, second]), None, {})
    index = Index(lib, [left, right])
    try:
        assert index.keys == [(1, 19), (1, 21), (1, 24), (2, 3), (2, 7)]
        expected = oracle(index, [first, second, first])
        assert index.choose(1, first)["clip"] == 1 and index.choose(1, first)["frame"] == 19
        assert index.choose(1, second)["clip"] == 1 and index.choose(1, second)["frame"] == 21
        return expected
    finally:
        index.close()


def measured_feet(clip, path, digest):
    names, frames, _, _, pos = raw_trc(path, digest)
    rows = np.searchsorted(frames, clip.frames)
    markers = {name: pos[rows, i][:, (0, 2)] for i, name in enumerate(names)}
    pelvis_front = (markers["L.ASIS"] + markers["R.ASIS"]) * 0.5
    rear = markers.get("V.Sacral")
    if rear is None:
        rear = (markers["L.PSIS"] + markers["R.PSIS"]) * 0.5
    center = (pelvis_front + rear) * 0.5
    right = markers["R.ASIS"] - markers["L.ASIS"]
    right /= np.linalg.norm(right, axis=1, keepdims=True)
    # The anterior vector projected off the hip axis is independent of the room's construction.
    front = pelvis_front - rear
    front -= np.sum(front * right, axis=1, keepdims=True) * right
    front /= np.linalg.norm(front, axis=1, keepdims=True)
    expected = []
    for name in ("L.Heel", "R.Heel"):
        offset = markers[name] - center
        expected.append(np.column_stack((np.sum(offset * front, axis=1), np.sum(offset * right, axis=1))))
    observed = np.array([view(clip, i)["heels"] for i in range(len(rows))])
    error = float(np.max(np.abs(observed - np.stack(expected, axis=1))))
    if not error < 1e-9:
        raise AssertionError(f"displayed heel offsets disagree with measured marker axes by {error:.9f} m")
    return {"checked_poses": len(rows), "max_metres": error}


def main(a):
    room = Room(a.sources)
    try:
        actual = room.observe.feature
        flags = Counter(
            room.at(i, "walk")["transition"]["state"] for i in range(len(actual))
        )
        witness = dict(
            sources=room.metadata(),
            index_measured_heel_axes=measured_feet(room.train, *a.sources[2:4]),
            holdout_measured_heel_axes=measured_feet(room.observe, *a.sources[4:6]),
            real_holdout_oracle=oracle(room.index, actual),
            steady_holdout=latency(room.index, actual),
            transition_counts=dict(flags),
            passthrough=boundary(room),
            quintic=polynomial(room.lib),
            lean=lean(room.lib),
            controlled_8192=stress(room.lib, room.train),
            controlled_multi_clip_order=multi_clip_order(room.lib),
        )
    finally:
        room.close()
    a.out.write_text(json.dumps(witness, indent=2) + "\n")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("sources", nargs=6)
    ap.add_argument("--out", type=Path, required=True)
    main(ap.parse_args())
