"""【模块职责】验证 zenith.mesh.native.skin_arrays 对非有限、负值与布尔蒙皮权重的显式拦截及零填充兼容。
【上游入口与下游输出】pytest 直接运行本文件；构造最小合成蒙皮字典验证异常拦截与合法矩阵输出不变。
【线程模型与不变量】纯内存单元测试，无外部资产读取或写盘；不改变原版蒙皮骨骼表顺序与归一化精度。
【安全修改指南（供人类与轻量 AI 阅读）】修改 native.py 后执行 pytest -q zenith/mesh/test_l163_dds_volume_dqs_native.py 复验。
"""

import sys
from pathlib import Path

import numpy as np
import pytest

ROOT = Path(__file__).resolve().parents[2]
for candidate in (str(ROOT), str(ROOT / "tools"), str(ROOT / "model_viewer_upgrade")):
    if candidate not in sys.path:
        sys.path.insert(0, candidate)

from zenith.mesh import native


def _skin_source(joints, weights):
    return {
        "has_skin": True,
        "joints": joints,
        "weights": weights,
    }


@pytest.mark.parametrize(
    "bad_weight",
    [float("nan"), np.nan, -0.5, float("inf"), float("-inf"), True, False, np.bool_(True)],
)
def test_skin_arrays_rejects_invalid_weights(bad_weight):
    source = _skin_source(
        joints=[(0, 1), (1, 2), (2, 0)],
        weights=[(1.0, bad_weight), (1.0, 0.0), (1.0, 0.0)],
    )
    with pytest.raises(ValueError, match="Source skin weights must be finite and non-negative"):
        native.skin_arrays(source, 3)


def test_skin_arrays_rejects_blindspot_mixed_nan_and_negative_weights():
    source = _skin_source(
        joints=[(0, 1), (1, 2), (2, 0)],
        weights=[(1.0, float("nan")), (1.0, -0.5), (1.0, 0.0)],
    )
    with pytest.raises(ValueError, match="Source skin weights must be finite and non-negative"):
        native.skin_arrays(source, 3)


def test_skin_arrays_preserves_zero_padding_weights():
    source = _skin_source(
        joints=[
            (3, 1, 99, 100),
            (1, 3, 99, 100),
            (3, 99, 100, 101),
        ],
        weights=[
            (0.75, 0.25, 0.0, -0.0),
            (0.4, 0.6, 0.0, 0.0),
            (1.0, 0.0, -0.0, 0.0),
        ],
    )
    bones, weights = native.skin_arrays(source, 3)
    assert np.array_equal(bones, np.array([1, 3], dtype=np.int64))
    assert weights.dtype == np.float64
    expected = np.array(
        [
            [0.25, 0.75],
            [0.4, 0.6],
            [0.0, 1.0],
        ],
        dtype=np.float64,
    )
    assert np.allclose(weights, expected, atol=1e-12)
