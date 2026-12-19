"""【模块职责】查验摄影动作解析边界与只依赖授权摘要的绑定。
【上游入口与下游输出】只用第一方短夹具，既不携原件也不写正式目录。
【线程模型与不变量】每个临时目录相互独立，不启动网络或打开动作资产。
【安全修改指南】不接受重复、未知动作或错误表摘要，保持三字段顺序无关。
"""
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest

from zenith_expressions import TABLE, configure, identify, read_catalog


def xml(inner):
    return (f'<allm version="(0,0)"><ActionExpressionInfo type="{TABLE}">'
            f'<Actions type="array">{inner}</Actions></ActionExpressionInfo></allm>').encode("utf-16")


ROW = (f'<item type="{TABLE}::Action"><ActionId type="wstring" value="OwnPose"/>'
       '<Index type="int" value="1"/><Name type="locale" value="Mine.Label"/></item>')


class ExpressionTests(unittest.TestCase):
    def test_exact_shape_without_order(self):
        self.assertEqual(read_catalog(xml(ROW))["entries"],
                         [{"index": 1, "label": "Mine.Label", "id": "OwnPose"}])

    def test_reject_unsupported_and_duplicate(self):
        cases = (xml(ROW + ROW), xml(ROW.replace('type="int"', 'type="locale"')),
                 b"<!DOCTYPE test><test/>", b"<")
        for payload in cases:
            with self.assertRaises(ValueError):
                read_catalog(payload)

    def test_only_owner_bound_digest_selects(self):
        raw = xml(ROW)
        pin = read_catalog(raw)["source_sha256"]
        digest = "2" * 64
        clip = SimpleNamespace(report={"sourceSha256": {"anim": digest}})
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "actions.xml"
            manifest = Path(folder) / "rules.json"
            path.write_bytes(raw)
            data = {"source_sha256": pin, "bindings": [{"action_id": "OwnPose", "clip_sha256": digest}]}
            manifest.write_text(json.dumps(data))
            self.assertIsNone(identify(configure(path, None), clip))
            self.assertEqual(identify(configure(path, manifest), clip), "OwnPose")
            clip.report["sourceSha256"]["anim"] = "3" * 64
            self.assertIsNone(identify(configure(path, manifest), clip))
            data["source_sha256"] = "0" * 64
            manifest.write_text(json.dumps(data))
            with self.assertRaises(ValueError):
                configure(path, manifest)


if __name__ == "__main__":
    unittest.main()
