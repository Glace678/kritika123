"""【模块职责】从操作者选定的 OpenSim Y-up、X/Z 地平面的行走 TRC 计算 18 维特征。
【上下游】只接受有单位、固定频率和明确标记的普通文本；返回保留原编号的只读非战斗样本。
【不变量】缺失点不插补；任一所需窗口缺失即弃，不跨片、不从动作名猜测战斗授权。
【修改指南】髋骨/骶骨中心是质心代理，不宣称为全身质心；新增坐标约定请显式版本化。
"""

from dataclasses import dataclass
import hashlib
from pathlib import Path
import numpy as np

HORIZONS = (0.2, 0.4, 0.6)
UNITS = {"mm": 0.001, "cm": 0.01, "m": 1.0}
FEATURES = (
    "future_forward_right_m",
    "future_heading_dot_forward_right",
    "left_right_heel_planar_m_s",
    "pelvis_planar_m_s",
)


def checked(path, digest, max_bytes=16 * 1024**2):
    path = Path(path)
    if (
        path.is_symlink()
        or not path.is_file()
        or not 0 < path.stat().st_size <= max_bytes
    ):
        raise ValueError("select a regular bounded local file")
    with path.open("rb") as source:
        if hashlib.file_digest(source, "sha256").hexdigest() != digest:
            raise ValueError("local file digest mismatch")
    return path.resolve()


def identity(path):
    with Path(path).open("rb") as source:
        return hashlib.file_digest(source, "sha256").hexdigest()


def split_rows(lines, columns):
    rows = []
    for line in lines:
        if not line.strip():
            continue
        fields = line.rstrip("\r\n").split("\t")
        if len(fields) < columns or any(x.strip() for x in fields[columns:]):
            raise ValueError("TRC row does not match declared marker geometry")
        rows.append([float(x) if x.strip() else np.nan for x in fields[:columns]])
    return np.asarray(rows, dtype=float)


def raw_trc(path, digest):
    data = checked(path, digest).read_text(encoding="utf-8-sig").splitlines()
    if (
        len(data) < 7
        or not data[0].startswith("PathFileType")
        or not data[3].startswith("Frame#")
    ):
        raise ValueError("expected OpenSim text marker trajectories")
    meta = dict(zip(data[1].split(), data[2].split(), strict=True))
    names = [x.strip() for x in data[3].split("\t")[2:] if x.strip()]
    n, rate = int(meta["NumFrames"]), float(meta["DataRate"])
    if len(names) != int(meta["NumMarkers"]) or len(set(names)) != len(names):
        raise ValueError("duplicate or incomplete marker catalog")
    if (
        not 5 <= rate <= 480
        or not 2 <= n <= 150000
        or len(names) > 256
        or meta["Units"] not in UNITS
    ):
        raise ValueError("unsupported frame geometry, rate or units")
    table = split_rows(data[5:], 2 + 3 * len(names))
    if table.shape != (n, 2 + 3 * len(names)) or not np.all(np.isfinite(table[:, :2])):
        raise ValueError("incomplete frame or time rows")
    frames = table[:, 0]
    if (
        np.any(frames < 0)
        or np.any(frames > 2**32 - 1)
        or np.any(frames != np.floor(frames))
        or np.any(np.diff(frames) != 1)
    ):
        raise ValueError("source frame numbers must be consecutive integers")
    # 公开 60 Hz TRC 的实际时间标签只到毫秒；仅容许单帧半毫秒舍入，
    # 不按宽松步长逐项累积漂移，也不覆盖原时间戳。
    phase = table[:, 1] - (table[0, 1] + np.arange(n) / rate)
    if np.any(np.diff(table[:, 1]) <= 0) or np.max(np.abs(phase)) > 0.000501:
        raise ValueError("irregular timestamps cannot silently be resampled")
    pos = table[:, 2:].reshape(n, len(names), 3) * UNITS[meta["Units"]]
    return names, frames.astype("u4"), table[:, 1], rate, pos


def normalize(v):
    norm = np.linalg.norm(v, axis=1, keepdims=True)
    return np.divide(v, norm, out=np.full_like(v, np.nan), where=norm > 1e-7)


def geometry(names, pos):
    planar = {name: pos[:, i][:, (0, 2)] for i, name in enumerate(names)}
    left, right = planar["L.ASIS"], planar["R.ASIS"]
    front = 0.5 * (left + right)
    rear = planar.get("V.Sacral")
    if rear is None:
        rear = 0.5 * (planar["L.PSIS"] + planar["R.PSIS"])
    axis = normalize(right - left)
    forward = np.column_stack((axis[:, 1], -axis[:, 0]))
    sign = np.sign(np.sum((front - rear) * forward, axis=1, keepdims=True))
    forward = forward * np.where(sign == 0, np.nan, sign)
    pelvis = (front + rear) * 0.5
    return pelvis, forward, axis, planar["L.Heel"], planar["R.Heel"]


def pairs(v, forward, right):
    return np.stack((np.sum(v * forward, axis=-1), np.sum(v * right, axis=-1)), axis=-1)


@dataclass
class Clip:
    frames: np.ndarray
    feature: np.ndarray
    pose: np.ndarray
    report: dict


def make_features(path, digest):
    names, frames, t, rate, pos = raw_trc(path, digest)
    root, forward, right, left_heel, right_heel = geometry(names, pos)
    offsets = np.rint(np.array(HORIZONS) * rate).astype(int)
    if not np.allclose(offsets / rate, HORIZONS, atol=0.0001):
        raise ValueError(
            "this version requires 0.2/0.4/0.6 s to fall on recorded frames"
        )
    idx = np.arange(1, len(root) - offsets[-1])
    future = idx[:, None] + offsets
    displacement = pairs(
        root[future] - root[idx, None], forward[idx, None], right[idx, None]
    )
    heading = pairs(forward[future], forward[idx, None], right[idx, None])
    dt = (t[idx + 1] - t[idx - 1])[:, None]
    velocities = [
        pairs((v[idx + 1] - v[idx - 1]) / dt, forward[idx], right[idx])
        for v in (left_heel, right_heel, root)
    ]
    features = np.column_stack(
        (displacement.reshape(-1, 6), heading.reshape(-1, 6), *velocities)
    )
    pose = np.concatenate((root, left_heel, right_heel, forward), axis=1)
    invalid = np.any(~np.isfinite(np.column_stack((pose, right))), axis=1)
    bad = np.r_[0, np.cumsum(invalid)]
    valid = (bad[idx + offsets[-1] + 1] == bad[idx - 1]) & np.isfinite(features).all(
        axis=1
    )
    if not np.any(valid):
        raise ValueError("no complete 18-D noncombat observation windows")
    report = dict(
        source_sha256=digest,
        source_frames=len(t),
        rate_hz=rate,
        max_timestamp_rounding_ms=float(
            np.max(np.abs(t - (t[0] + np.arange(len(t)) / rate))) * 1000
        ),
        offset_samples=offsets.tolist(),
        discarded_missing_windows=int((~valid).sum()),
        invalid_marker_frames=int(invalid.sum()),
        rows=int(valid.sum()),
        units="metres, seconds; source converted; x/z horizontal",
        pelvis_displacement_m=float(
            np.linalg.norm(root[idx[valid][-1]] - root[idx[valid][0]])
        ),
    )
    return Clip(
        frames[idx[valid]], features[valid].astype("f4"), pose[idx[valid]], report
    )
