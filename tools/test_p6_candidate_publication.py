# 【模块职责】实际散装候选CLI在部分写盘/同步失败时不公布不完整的JSON。
# 【上游入口与下游输出】使用自己的三份控制表与一个粒子文件，调用原命令参数。
# 【线程模型与不变量】独占临时目录；原资料和已有候选永不覆盖。
# 【安全修改指南（供人类与轻量 AI 阅读）】只注入自己的输出文件故障，不测试保护资源。
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from p6_assets import digest
from p6_vfx_compiler import main

CANDIDATE = "AppleMain/Effect/Particle2/dust.particleinfo2"


def own_xml(body):
    return b"\xff\xfe" + body.encode("utf-16le")


def fixture(root):
    source = root / "loose"
    files = {CANDIDATE: own_xml('<p><Spawn><Amount value="20"/></Spawn></p>')}
    for name in ("AoeVisualInfo", "DamageFontInfo", "OutlineInfo"):
        files["Common/Database/" + name + ".xml"] = own_xml("<root/>")
    for name, contents in files.items():
        path = source / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(contents)
    return source, files


class InterruptedWriter:
    def __init__(self, stream):
        self.stream = stream

    def __enter__(self):
        self.stream.__enter__()
        return self

    def __exit__(self, *args):
        return self.stream.__exit__(*args)

    def write(self, contents):
        self.stream.write(contents[:7])
        self.stream.flush()
        raise OSError("injected ordinary partial output")


class P6CandidatePublication(unittest.TestCase):
    def verify_retry(self, source, files, target):
        main(["scan-candidates", str(source), "--out", str(target)])
        raw = target.read_bytes()
        self.assertEqual(json.loads(raw), {CANDIDATE: digest(files[CANDIDATE])})
        for name, contents in files.items():
            self.assertEqual((source / name).read_bytes(), contents)
        with self.assertRaises(FileExistsError):
            main(["scan-candidates", str(source), "--out", str(target)])
        self.assertEqual(target.read_bytes(), raw)

    def test_partial_write_keeps_target_absent(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            source, files = fixture(root)
            target = root / "candidate.json"
            ordinary_open = Path.open

            def interrupted(path, *args, **kwargs):
                stream = ordinary_open(path, *args, **kwargs)
                if path.name == target.name and args[:1] == ("xb",):
                    return InterruptedWriter(stream)
                return stream

            with patch.object(Path, "open", interrupted):
                with self.assertRaisesRegex(OSError, "injected ordinary partial output"):
                    main(["scan-candidates", str(source), "--out", str(target)])
            self.assertFalse(target.exists())
            self.verify_retry(source, files, target)

    def test_failed_sync_keeps_target_absent(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            source, files = fixture(root)
            target = root / "candidate.json"
            with patch("os.fsync", side_effect=OSError("injected ordinary sync failure")):
                with self.assertRaisesRegex(OSError, "injected ordinary sync failure"):
                    main(["scan-candidates", str(source), "--out", str(target)])
            self.assertFalse(target.exists())
            self.verify_retry(source, files, target)


if __name__ == "__main__":
    unittest.main()
