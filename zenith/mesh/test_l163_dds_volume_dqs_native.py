"""【模块职责】验证 dds.py UNORM16 缩放公式在大尺度/次正规尺度无溢出，并统一拒绝 bool 等非法 scale。
【上游入口与下游输出】调用 zenith.mesh.dds.{encode_unorm,decode_unorm,layout}，输出 pytest 回归断言结果。
【线程模型与不变量】纯内存数组单测，不触碰磁盘或外部资源，断言全程 0 RuntimeWarning 与 0 NaN/Inf。
【安全修改指南（供人类与轻量 AI 阅读）】修改 dds.py 量化或反量化公式后运行 pytest 本文件。
"""

import math
import sys
import warnings

import numpy as np
import pytest

from zenith.mesh import dds


def test_encode_unorm_large_scale_no_overflow():
    scale = 1e308
    with warnings.catch_warnings():
        warnings.simplefilter("error", RuntimeWarning)
        encoded = dds.encode_unorm([-1e308, 0.0, 1e308], scale)

    assert encoded.dtype == np.dtype("<u2")
    assert encoded.tolist() == [0, 32768, 65535]


def test_decode_unorm_large_scale_all_finite():
    scale = 1e308
    samples = [0, 32767.5, 32768, 65535]
    with warnings.catch_warnings():
        warnings.simplefilter("error", RuntimeWarning)
        decoded = dds.decode_unorm(samples, scale)

    assert np.isfinite(decoded).all()
    assert decoded[0] == -scale
    assert decoded[1] == 0.0
    assert decoded[2] > 0.0
    assert decoded[3] == scale


@pytest.mark.parametrize("scale", [sys.float_info.max, np.nextafter(0.0, 1.0)])
def test_unorm_extreme_scales_no_nan_inf_or_warning(scale):
    distances = np.array([-scale, 0.0, scale], dtype=np.float64)
    with warnings.catch_warnings():
        warnings.simplefilter("error", RuntimeWarning)
        encoded = dds.encode_unorm(distances, scale)
        decoded = dds.decode_unorm(encoded, scale)

    assert encoded.tolist() == [0, 32768, 65535]
    assert np.isfinite(decoded).all()
    assert decoded[0] == -scale
    assert decoded[2] == scale


def test_layout_large_scale_does_not_collapse():
    scale = 1e308
    base = np.linspace(-1.0, 1.0, 16 * 16, dtype=np.float64).reshape(16, 16) * scale
    frames = np.stack([base for _ in range(16)], axis=0)

    with warnings.catch_warnings():
        warnings.simplefilter("error", RuntimeWarning)
        packed, meta = dds.layout(frames, cols=4, gutter=2)

    assert packed.dtype == np.dtype("<u2")
    assert meta["scalePx"] == scale
    assert int(packed.min()) == 0
    assert int(packed.max()) == dds.UNORM_MAX
    assert len(np.unique(packed)) > 1


@pytest.mark.parametrize(
    "bad_scale",
    [True, False, np.bool_(True), np.bool_(False), None, "1.0", 0, 0.0, -1.0, math.nan, math.inf, -math.inf, 10**400],
)
def test_encode_unorm_rejects_invalid_scale(bad_scale):
    with pytest.raises(ValueError):
        dds.encode_unorm([0.0], bad_scale)


def test_decode_unorm_rejects_overflowing_out_of_range_samples():
    with warnings.catch_warnings():
        warnings.simplefilter("error", RuntimeWarning)
        with pytest.raises(ValueError):
            dds.decode_unorm([1e10], 1e308)


@pytest.mark.parametrize("scale", [1.0, 12.5, 256.0])
def test_unorm_normal_scale_roundtrip_regression(scale):
    distances = np.linspace(-scale, scale, 257, dtype=np.float64)
    expected = np.rint((0.5 + distances / (2.0 * scale)) * dds.UNORM_MAX).astype("<u2")

    with warnings.catch_warnings():
        warnings.simplefilter("error", RuntimeWarning)
        encoded = dds.encode_unorm(distances, scale)
        decoded = dds.decode_unorm(encoded, scale)

    assert np.array_equal(encoded, expected)
    assert np.isfinite(decoded).all()
    assert np.allclose(decoded, distances, atol=scale / dds.UNORM_MAX + 1e-12)
