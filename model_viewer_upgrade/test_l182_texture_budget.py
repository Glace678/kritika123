"""【模块职责】验证 p18_prop_view.py 的 GPU 贴图预算强审计、16K 恶意元数据 HTTP 422 拒载与 Mip 链字节口径一致性。
【上游入口与下游输出】供 pytest 直接执行，对照 tools/p9_texture_budget_auditor.py 与 zenith/mesh/dds.py 的只读口径。
【线程模型与不变量】纯内存测试，不写入工作区或修改公共工具，测试完成后自动恢复 monkeypatch。
【验证方法】运行 pytest model_viewer_upgrade/test_l182_texture_budget.py，要求全部用例通过且退出码为 0。
"""

import json
from pathlib import Path
import sys
from types import SimpleNamespace

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT))
sys.path.insert(0, str(REPO_ROOT / "model_viewer_upgrade"))
sys.path.insert(0, str(REPO_ROOT / "tools"))

import p18_prop_view
import p9_texture_budget_auditor as p9_auditor


class _FakeHandler:
    def __init__(self, path, bound_lib=object()):
        self.path = path
        self.server = SimpleNamespace(p18_prop=bound_lib)
        self.status = None
        self.body = None
        self.mime = None
        self.error_message = None

    def reply(self, data, mime):
        self.status = 200
        self.body = data
        self.mime = mime

    def send_error(self, code, message=""):
        self.status = code
        self.error_message = message


def _reference_mip_chain_bytes(width, height, mip_levels, block_bytes=0, stride=4):
    total = 0
    for i in range(mip_levels):
        x, y = max(1, width >> i), max(1, height >> i)
        row = ((x + 3) // 4) * block_bytes if block_bytes else x * stride
        total += row * ((y + 3) // 4 if block_bytes else y)
    return total


def test_empty_and_textureless_payload_zero_overhead(monkeypatch):
    assert p18_prop_view.audit_texture_budget([])["total_bytes"] == 0
    assert p18_prop_view.audit_texture_budget(None)["total_bytes"] == 0

    standard_payload = {
        "source": "authored perforated display tile",
        "unit": "display unit",
        "pieces": [{"positions": [], "triangles": [], "volume": 1.0}],
        "steps": [{"native_ns": 1000, "loops": 1, "holes": 2}],
    }
    monkeypatch.setattr(
        "tools.common.p18_prop_section.exhibition",
        lambda _lib, _angle, _depth: standard_payload,
    )
    handler = _FakeHandler("/zenith/prop-section/view/15/1")
    assert p18_prop_view.get(handler) is True
    assert handler.status == 200
    assert json.loads(handler.body.decode()) == standard_payload


def test_16k_rgba_15mip_rejected_by_auditor_and_http_422(monkeypatch):
    malicious = [
        {
            "width": 16384,
            "height": 16384,
            "channels": 4,
            "mip_levels": 15,
            "format": "rgba8",
        }
    ]
    with pytest.raises(ValueError, match="max_dim"):
        p18_prop_view.audit_texture_budget(malicious)

    poisoned_payload = {
        "source": "authored perforated display tile",
        "pieces": [],
        "steps": [],
        "textures": malicious,
    }
    monkeypatch.setattr(
        "tools.common.p18_prop_section.exhibition",
        lambda _lib, _angle, _depth: poisoned_payload,
    )
    handler = _FakeHandler("/zenith/prop-section/view/15/1")
    assert p18_prop_view.get(handler) is True
    assert handler.status == 422
    assert handler.body is None


def test_mip_chain_bytes_exact_parity_with_p9_auditor():
    # Compare against tools/p9_texture_budget_auditor.py fixture + inspect()
    for width, height, codec, fmt, block_bytes in [
        (2048, 1024, b"DXT1", "dxt1", 8),
        (512, 512, b"DXT5", "dxt5", 16),
        (31, 13, b"DXT1", "dxt1", 8),
    ]:
        dds = p9_auditor.fixture(width, height, codec)
        _, levels = p9_auditor.inspect(dds)
        expected = sum(level[2] for level in levels)
        assert expected == _reference_mip_chain_bytes(
            width, height, len(levels), block_bytes=block_bytes
        )
        audited = p18_prop_view.audit_texture_budget(
            [{"width": width, "height": height, "format": fmt, "mip_levels": len(levels)}]
        )
        assert audited["total_bytes"] == expected

    # Uncompressed RGBA8 and DDS L16
    rgba_expected = _reference_mip_chain_bytes(512, 256, 10, block_bytes=0, stride=4)
    l16_expected = 512 * 512 * 2
    combined = p18_prop_view.audit_texture_budget(
        [
            {"width": 512, "height": 256, "channels": 4, "mip_levels": 10, "format": "rgba8"},
            {"width": 512, "height": 512, "mip_levels": 1, "format": "l16"},
        ]
    )
    assert combined["total_bytes"] == rgba_expected + l16_expected


@pytest.mark.parametrize(
    "bad_entry",
    [
        {"width": 0, "height": 64, "channels": 4, "mip_levels": 1},
        {"width": -128, "height": 64, "channels": 4, "mip_levels": 1},
        {"width": 64, "height": float("nan"), "channels": 4, "mip_levels": 1},
        {"width": 64, "height": float("inf"), "channels": 4, "mip_levels": 1},
        {"width": True, "height": 64, "channels": 4, "mip_levels": 1},
        {"width": 64, "height": 64, "channels": 0, "mip_levels": 1},
        {"width": 64, "height": 64, "channels": 4, "mip_levels": 0},
        {"width": 64, "height": 64, "channels": 4, "mip_levels": 8},
        {"width": 64, "height": 64, "format": "unknown_codec", "mip_levels": 1},
    ],
)
def test_invalid_metadata_rejected(bad_entry):
    with pytest.raises(ValueError):
        p18_prop_view.audit_texture_budget([bad_entry])


def test_multi_texture_cumulative_budget_cap():
    # Two 2048x2048 RGBA8 textures = 2 * 16 MiB = 32 MiB > 16 MiB default budget
    textures = [
        {"width": 2048, "height": 2048, "channels": 4, "mip_levels": 1, "format": "rgba8"},
        {"width": 2048, "height": 2048, "channels": 4, "mip_levels": 1, "format": "rgba8"},
    ]
    with pytest.raises(ValueError, match="budget exceeded"):
        p18_prop_view.audit_texture_budget(textures, max_dim=4096, budget_bytes=16 * 1024 * 1024)


def test_allow_downsample_mode_caps_16k_and_dxt1_alignment():
    result = p18_prop_view.audit_texture_budget(
        [
            {"width": 16384, "height": 16384, "channels": 4, "mip_levels": 15, "format": "rgba8"},
            {"width": 2048, "height": 2048, "mip_levels": 12, "format": "dxt1"},
        ],
        max_dim=2048,
        budget_bytes=4 * 1024 * 1024,
        allow_downsample=True,
    )
    assert result["ok"] is True
    assert result["downsampled"] is True
    assert result["total_bytes"] <= 4 * 1024 * 1024
    for item in result["entries"]:
        assert item["width"] <= 2048
        assert item["height"] <= 2048
    dxt1_entry = result["entries"][1]
    assert dxt1_entry["width"] % 4 == 0
    assert dxt1_entry["height"] % 4 == 0


def test_static_asset_serves_texture_budget_js():
    handler = _FakeHandler("/zenith/prop-section/texture_budget.js", bound_lib=None)
    assert p18_prop_view.get(handler) is True
    assert handler.status == 200
    assert handler.mime == "application/javascript"
    assert b"TextureBudgetLedger" in handler.body
