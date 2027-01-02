"""【模块职责】验证 zenith.mesh.native.skin_arrays 对非有限、负值及布尔蒙皮权重的显式拒绝与零填充兼容。
【上游入口与下游输出】pytest 直接执行本测试；构造最小蒙皮字典输入，校验非法权重抛 ValueError 且合法数据输出不变。
【线程模型与不变量】纯内存同步单元测试，无外部资源读取或写盘；不改变原版合法蒙皮骨骼顺序与归一化结果。
【安全修改指南（供人类与轻量 AI 阅读）】变更 native.skin_arrays 后运行 pytest -q zenith/mesh/test_l163_dds_volume_dqs_native.py 复验。
"""

import math
from pathlib import Path
import sys

import numpy as np
import pytest

ROOT = Path(__file__).resolve().parents[2]
for candidate in (str(ROOT), str(ROOT / "tools"), str(ROOT / "model_viewer_upgrade")):
    if candidate not in sys.path:
        sys.path.insert(0, candidate)

from zenith.mesh import native


@pytest.mark.parametrize(
    "bad_weight",
    [
        float("nan"),
        np.float64("nan"),
        -0.5,
        -1e-6,
        float("inf"),
        float("-inf"),
        True,
        False,
        np.bool_(True),
        np.bool_(False),
    ],
)
def test_skin_arrays_rejects_invalid_weights(bad_weight):
    source = {
        "has_skin": True,
        "joints": [(0, 1), (0, 1), (1, 0)],
        "weights": [(1.0, bad_weight), (0.6, 0.4), (1.0, 0.0)],
    }
    with pytest.raises(ValueError, match="Source skin weights must be finite and non-negative"):
        native.skin_arrays(source, 3)


def test_skin_arrays_rejects_blindspot_repro_payload():
    source = {
        "has_skin": True,
        "joints": [(0, 1), (0, 1), (0, 1)],
        "weights": [(1.0, math.nan), (1.0, -0.5), (1.0, 0.0)],
    }
    with pytest.raises(ValueError, match="Source skin weights must be finite and non-negative"):
        native.skin_arrays(source, 3)


def test_skin_arrays_skips_zero_padding_and_preserves_normalized_output():
    source = {
        "has_skin": True,
        "joints": [
            (5, 2, 9, 11),
            (2, 5, 9, 11),
            (5, 9, 2, 11),
        ],
        "weights": [
            (0.75, 0.25, 0.0, -0.0),
            (0.4, 0.6004, 0.0, 0.0),
            (1.0, 0.0, -0.0, 0.0),
        ],
    }
    bones, weights = native.skin_arrays(source, 3)
    assert np.array_equal(bones, np.array([2, 5], dtype=np.int64))
    assert weights.dtype == np.float64
    expected = np.array(
        [
            [0.25, 0.75],
            [0.4 / 1.0004, 0.6004 / 1.0004],
            [0.0, 1.0],
        ],
        dtype=np.float64,
    )
    assert np.allclose(weights, expected, rtol=0.0, atol=1e-15)


def test_skin_arrays_without_skin_returns_static_channel():
    source = {"has_skin": False, "joints": [], "weights": []}
    bones, weights = native.skin_arrays(source, 4)
    assert bones.size == 0
    assert bones.dtype == np.int64
    assert weights.shape == (4, 1)
    assert np.array_equal(weights, np.ones((4, 1), dtype=np.float64))
