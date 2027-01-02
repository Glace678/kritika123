"""【模块职责】验证 dds.py UNORM16 编解码在超大/极小合法尺度下无 2*scale 溢出、拒绝 bool 尺度并保持常规精度。
【上游入口与下游输出】直接调用 zenith.mesh.dds.{encode_unorm,decode_unorm,layout,write_l16,read_l16}，输出 pytest 断言结果。
【线程模型与不变量】纯内存数组单测，不触碰磁盘或外部资产，且全程强制 RuntimeWarning 为错误。
【安全修改指南（供人类与轻量 AI 阅读）】修改 dds.py 缩放公式或入口校验后运行 pytest 本文件与既有 test_l163_*.py。
"""

import math
import sys
import warnings

import numpy as np
import pytest

from zenith.mesh import dds


def test_dds_encode_unorm_large_scale_no_overflow():
    scale = 1e308
    distances = np.array([-1e308, 0.0, 1e308], dtype=np.float64)
    with warnings.catch_warnings():
        warnings.simplefilter("error", RuntimeWarning)
        encoded = dds.encode_unorm(distances, scale)

    assert encoded.dtype == np.dtype("<u2")
    assert encoded.tolist() == [0, 32768, 65535]


def test_dds_encode_unorm_extreme_float_bounds():
    for scale in (sys.float_info.max, np.nextafter(0.0, 1.0)):
        distances = np.array([-scale, 0.0, scale], dtype=np.float64)
        with warnings.catch_warnings():
            warnings.simplefilter("error", RuntimeWarning)
            encoded = dds.encode_unorm(distances, scale)
        assert encoded.tolist() == [0, 32768, 65535]


def test_dds_decode_unorm_large_scale_all_finite():
    scale = 1e308
    samples = np.array([0.0, 32767.5, 32768.0, 65535.0], dtype=np.float64)
    with warnings.catch_warnings():
        warnings.simplefilter("error", RuntimeWarning)
        decoded = dds.decode_unorm(samples, scale)

    assert np.isfinite(decoded).all()
    assert decoded[0] == -scale
    assert decoded[1] == 0.0
    assert 0.0 < decoded[2] < scale
    assert decoded[3] == scale


def test_dds_decode_unorm_max_float_scale_all_finite():
    scale = sys.float_info.max
    samples = np.array([0.0, 32767.5, 32768.0, 65535.0], dtype=np.float64)
    with warnings.catch_warnings():
        warnings.simplefilter("error", RuntimeWarning)
        decoded = dds.decode_unorm(samples, scale)

    assert np.isfinite(decoded).all()
    assert decoded[0] == -scale
    assert decoded[1] == 0.0
    assert decoded[3] == scale


def test_dds_layout_large_scale_does_not_collapse():
    frames = np.full((16, 16, 16), -1e308, dtype=np.float64)
    frames[:, :, 8:] = 1e308
    frames[:, 0, 0] = 0.0

    with warnings.catch_warnings():
        warnings.simplefilter("error", RuntimeWarning)
        atlas, meta = dds.layout(frames, cols=4, gutter=2)
        blob = dds.write_l16(atlas)
        restored = dds.read_l16(blob)

    assert meta["scalePx"] == 1e308
    assert np.array_equal(restored, atlas)
    left, top, width, height = meta["rectangles"][0]
    first_frame = restored[top:top + height, left:left + width]
    assert int(first_frame[0, 0]) == 32768
    assert int(first_frame[1, 0]) == 0
    assert int(first_frame[1, 8]) == 65535


@pytest.mark.parametrize(
    "bad_scale",
    [True, False, np.bool_(True), np.bool_(False), math.nan, math.inf, -math.inf, 0, 0.0, -1.0, None, "1.0"],
)
def test_dds_encode_unorm_rejects_bool_and_invalid_scale(bad_scale):
    with pytest.raises(ValueError):
        dds.encode_unorm([0.0], bad_scale)


@pytest.mark.parametrize("scale", [1.0, 12.5, 256.0])
def test_dds_normal_scale_roundtrip_regression(scale):
    distances = np.linspace(-scale, scale, 257, dtype=np.float64)
    with warnings.catch_warnings():
        warnings.simplefilter("error", RuntimeWarning)
        encoded = dds.encode_unorm(distances, scale)
        decoded = dds.decode_unorm(encoded, scale)

    expected_encoded = np.rint((0.5 + distances / (2.0 * scale)) * dds.UNORM_MAX).astype("<u2")
    assert np.array_equal(encoded, expected_encoded)
    assert np.isfinite(decoded).all()
    assert np.allclose(decoded, distances, atol=2.0 * scale / dds.UNORM_MAX)
