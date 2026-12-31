"""【模块职责】验证 model_viewer_upgrade/p18_prop_view.py 的几何载荷强校验与 HTTP 422 阻断逻辑。
【上下游】直接测试 validate_prop_payload 与 get(handler)，并与 tools/common/p18_section_props.py 标准双孔展板对照。
【线程模型与不变量】纯离线单元测试，不加载原生动态库，不修改仓库文件或持久化状态。
【验证】运行 pytest model_viewer_upgrade/test_l182_prop_view_guards.py，全部用例须返回退出码 0。
"""

import copy
import json
from pathlib import Path
import sys
import types

import pytest

_REPO_ROOT = str(Path(__file__).resolve().parent.parent)
if _REPO_ROOT not in sys.path:
    sys.path.insert(0, _REPO_ROOT)

from model_viewer_upgrade import p18_prop_view
from tools.common.p18_section_props import tile


def _make_normal_payload():
    prop = tile()
    piece = {
        "positions": prop["positions"],
        "triangles": prop["triangles"],
        "cap_begin": len(prop["triangles"]),
        "center": [0.0, 0.0, 0.0],
        "inertia": [1.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 1.0],
        "cap_area": 0.0,
        "cap_corner_uv": [],
        "cap_normal": [0.0, 0.0, 1.0],
        "volume": 62.0,
        "loops": 3,
        "holes": 2,
        "euler": -2,
        "old_caps": [],
        "cut_layer": 1,
    }
    return {
        "source": "authored perforated display tile",
        "unit": "display unit",
        "pieces": [piece],
        "steps": [
            {
                "native_ns": 125000,
                "triangles": len(prop["triangles"]),
                "plane": [0.0, 0.24, 1.0, 0.08],
                "loops": 3,
                "holes": 2,
            }
        ],
    }


class _FakeHandler:
    def __init__(self, path, lib=object()):
        self.path = path
        self.server = types.SimpleNamespace(p18_prop=lib)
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


def _invoke_get_with_payload(monkeypatch, payload):
    fake_module = types.ModuleType("tools.common.p18_prop_section")
    fake_module.exhibition = lambda lib, angle, depth: payload
    monkeypatch.setitem(sys.modules, "tools.common.p18_prop_section", fake_module)
    handler = _FakeHandler("/zenith/prop-section/view/15/1")
    handled = p18_prop_view.get(handler)
    assert handled is True
    return handler


def test_normal_tile_payload_passes_byte_identical(monkeypatch):
    payload = _make_normal_payload()
    expected_bytes = json.dumps(
        payload, allow_nan=False, separators=(",", ":")
    ).encode()

    validated = p18_prop_view.validate_prop_payload(payload)
    assert validated is payload

    handler = _invoke_get_with_payload(monkeypatch, payload)
    assert handler.status == 200
    assert handler.mime == "application/json"
    assert handler.body == expected_bytes


@pytest.mark.parametrize(
    "case_name,mutator,expected_fragment",
    [
        (
            "empty_pieces",
            lambda p: p.update({"pieces": []}),
            "pieces must be a non-empty list",
        ),
        (
            "empty_positions",
            lambda p: p["pieces"][0].update({"positions": []}),
            "positions must be a non-empty list",
        ),
        (
            "empty_triangles",
            lambda p: p["pieces"][0].update({"triangles": []}),
            "triangles must be a non-empty list",
        ),
        (
            "nan_coordinate",
            lambda p: p["pieces"][0]["positions"][0].__setitem__(0, float("nan")),
            "non-finite",
        ),
        (
            "pos_inf_coordinate",
            lambda p: p["pieces"][0]["positions"][0].__setitem__(1, float("inf")),
            "non-finite",
        ),
        (
            "neg_inf_coordinate",
            lambda p: p["pieces"][0]["positions"][0].__setitem__(2, float("-inf")),
            "non-finite",
        ),
        (
            "cosmic_coordinate_positive",
            lambda p: p["pieces"][0]["positions"][0].__setitem__(0, 1e12),
            "MAX_COORD_EXTENT",
        ),
        (
            "cosmic_coordinate_negative",
            lambda p: p["pieces"][0]["positions"][0].__setitem__(2, -1e12),
            "MAX_COORD_EXTENT",
        ),
        (
            "triangle_index_too_large",
            lambda p: p["pieces"][0]["triangles"][0].__setitem__(2, 999999),
            "out of range",
        ),
        (
            "triangle_index_negative",
            lambda p: p["pieces"][0]["triangles"][0].__setitem__(0, -1),
            "out of range",
        ),
        (
            "triangle_index_bool",
            lambda p: p["pieces"][0]["triangles"][0].__setitem__(1, True),
            "non-integer",
        ),
        (
            "inverted_aabb_bounds",
            lambda p: p["pieces"][0].update(
                {"aabb": {"min": [5.0, 5.0, 5.0], "max": [-5.0, -5.0, -5.0]}}
            ),
            "inverted bounds",
        ),
    ],
)
def test_adversarial_payloads_rejected_with_http_422(
    monkeypatch, case_name, mutator, expected_fragment
):
    payload = copy.deepcopy(_make_normal_payload())
    mutator(payload)

    with pytest.raises(ValueError, match=expected_fragment):
        p18_prop_view.validate_prop_payload(payload)

    handler = _invoke_get_with_payload(monkeypatch, payload)
    assert handler.status == 422, f"{case_name} should return HTTP 422"
    assert expected_fragment in (handler.error_message or "")
