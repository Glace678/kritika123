"""【模块职责】验证本机脸部材质的明确许可、几何绑定和纹理解码契约。
【上游入口与下游输出】工坊单测使用自造三角形和本机临时许可；通过正常函数读取。
【线程模型与不变量】不接入多人网络、不改原件；测试素材与许可都不等同于原游戏资源。
【安全修改指南】保留缺省关闭、换剪辑、UV 经变更与歧义许可的反例。
"""
from base64 import b64decode
from copy import deepcopy
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from zenith_face_material import (
    FORMAT, approved, atlas_payload, attachment, configure_material, digest, topology_uv_sha,
)


def fixture():
    payload = {
        "source": {
            "triangles": 3, "vertices": 9, "indices": list(range(9)),
            "uv": [.11, .14, .39, .14, .18, .39, .59, .55, .77, .55, .59, .76, .52, .74, .69, .65, .75, .81],
            "positions": [float(index) / 30 for index in range(27)], "skinnedSource": True,
            "sourceSha256": "a" * 64,
        },
        "motion": {"method": "lbs", "faceOnly": False, "frame": 1},
    }
    permit = {
        "kind": FORMAT, "enabled": True, "sources": {"mesh": "a" * 64, "bone": "b" * 64, "anim": "c" * 64},
        "descriptor_sha256": "d" * 64, "expression_sha256": "e" * 64, "action": "OwnedPose",
        "topology_uv_sha256": topology_uv_sha(payload["source"]), "region": [.10, .10, .40, .40],
    }
    motion = {"sourceSha256": permit["sources"], "descriptorSha256": "d" * 64, "frames": 2}
    return permit, payload, motion


class FaceMaterialTest(unittest.TestCase):
    def test_owner_configuration_is_explicit(self):
        permit, _, _ = fixture()
        config = {"source_sha256": permit["expression_sha256"]}, {"c" * 64: "OwnedPose"}
        self.assertIsNone(configure_material(None, config))
        with TemporaryDirectory(prefix="owned-sdf-test-") as folder:
            path = Path(folder) / "allow.json"
            path.write_text(json.dumps(permit), encoding="utf-8")
            self.assertEqual(configure_material(path, config), permit)
            with self.assertRaises(ValueError):
                configure_material(path, (config[0], {}))
            with self.assertRaises(ValueError):
                configure_material(path, None)
            path.write_text(json.dumps(permit)[:-1] + ',"enabled": true}', encoding="utf-8")
            with self.assertRaises(ValueError):
                configure_material(path, config)

    def test_source_topology_and_current_pose_binding(self):
        permit, payload, motion = fixture()
        value = attachment(permit, motion, payload, "e" * 64, "OwnedPose", True, "source")
        self.assertEqual(b64decode(value["cornerMaskR8"]), b"\xff" * 3 + b"\x00" * 6)
        self.assertEqual(value["frame"], 1)
        changed = deepcopy(payload)
        changed["source"]["positions"][0] += 1
        next_value = attachment(permit, motion, changed, "e" * 64, "OwnedPose", True, "source")
        self.assertNotEqual(value["positionSha256"], next_value["positionSha256"])
        changed["source"]["uv"][0] += .0001
        self.assertIsNone(attachment(permit, motion, changed, "e" * 64, "OwnedPose", True, "source"))

    def test_nonmatching_frames_stay_neutral(self):
        permit, payload, motion = fixture()
        for catalog, action, active, version in (
                ("e" * 64, "OwnedPose", False, "source"), ("d" * 64, "OwnedPose", True, "source"),
                ("e" * 64, "OwnedPose", True, "refined"), ("e" * 64, "Other", True, "source")):
            self.assertIsNone(attachment(permit, motion, payload, catalog, action, active, version))
        different = dict(motion, sourceSha256=dict(motion["sourceSha256"], anim="a" * 64))
        self.assertIsNone(attachment(permit, different, payload, "e" * 64, "OwnedPose", True, "source"))
        payload["motion"]["method"] = "dqs"
        self.assertIsNone(attachment(permit, motion, payload, "e" * 64, "OwnedPose", True, "source"))

    def test_empty_or_invalid_chart_fails_closed(self):
        permit, payload, motion = fixture()
        invalid = ([0, 0, .4, .4], [.4, .6, .3, .7], [.01, .01, .9, .9], ["0.1", .1, .3, .3])
        for region in invalid:
            with self.assertRaises(ValueError):
                approved(dict(permit, region=region))
        with self.assertRaises(ValueError):
            distant = dict(permit, region=[.2, .8, .4, .9])
            attachment(distant, motion, payload, "e" * 64, "OwnedPose", True, "source")

    def test_exact_bounded_atlas(self):
        payload = atlas_payload()
        raw = b64decode(payload["pixels"], validate=True)
        self.assertEqual((payload["size"], payload["layers"], len(raw)), (64, 24, 196608))
        self.assertEqual(payload["digest"], digest(raw))
        self.assertEqual(digest(raw), "8874cb5813ad66bb383cb5d298dafa0a07d6f06617457d81c06192a44b1fd739")
        self.assertEqual(set(raw[1::2]), {0, 255})


if __name__ == "__main__":
    unittest.main()
