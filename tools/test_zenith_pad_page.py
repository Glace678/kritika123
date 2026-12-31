# 【模块职责】检查静态练习目录、页码、绑定和留白的交互边界。
# 【上游入口与下游输出】由测试进程直接驱动 load_profile、Pad 和 Seat，不连接账号或网络。
# 【线程模型与不变量】每例使用合成目录，未绑定槽没有按下、释放或普通攻击。
# 【安全修改指南（供人类与轻量 AI 阅读）】不能以错误摘要、错职业、重复键或空槽冒充有效动作。

from hashlib import sha256
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest

from zenith_pad import Pad, bindings
from zenith_pad_command import load_profile
from zenith_pad_page import SCOPE, catalog_entries, select_page
from zenith_pad_practice import Seat


def sample(count):
    rows = []
    for index in range(1, 33):
        choices = [0x80000000 + 1000 * index + j for j in range(count)]
        rows.append(dict(id=index, keys=choices))
    return dict(classes=rows, scope=SCOPE, formal_acceptance=False)


def choose(data, page=1, role=1):
    return select_page(dict(uids=[3, 9], page=page, class_type=role), data, "digest")


class Groups(unittest.TestCase):
    def test_page_extremes(self):
        for count in (1, 6, 15, 16, 17, 31, 32, 33, 127, 128):
            data = sample(count)
            all_slots = []
            for page in range(1, (count + 15) // 16 + 1):
                slots, info = choose(data, page, 32)
                n = info["active_slots"]
                self.assertTrue(all(slots[:n]))
                self.assertEqual(slots[n:], (None,) * (16 - n))
                all_slots.extend(slots[:n])
            self.assertEqual(all_slots, data["classes"][31]["keys"])
            with self.assertRaises(ValueError):
                choose(data, info["page_count"] + 1)

    def test_invalid_or_incomplete(self):
        for bad in (0, 129):
            with self.assertRaises(ValueError):
                choose(sample(bad))
        for page in (0, 3, 1.0, True):
            with self.assertRaises(ValueError):
                choose(sample(17), page)
        for role in (0, 33, True, 1.0):
            with self.assertRaises(ValueError):
                choose(sample(17), 2, role)
        data = sample(17)
        data["classes"].pop()
        with self.assertRaises(ValueError):
            catalog_entries(data)

    def test_unselected_page_checked(self):
        for value in (1 << 32, 0, None, True, 1.0, -1):
            data = sample(17)
            data["classes"][-1]["keys"][-1] = value
            with self.assertRaises(ValueError):
                choose(data)
        data = sample(17)
        row = data["classes"][12]
        row["keys"][-1] = row["keys"][0]
        with self.assertRaises(ValueError):
            choose(data)

    def test_roles_and_scope(self):
        data = sample(16)
        data["classes"][1]["id"] = 1
        with self.assertRaises(ValueError):
            choose(data)
        for key, value in (("formal_acceptance", True), ("scope", "other"), ("roster", [])):
            with self.assertRaises(ValueError):
                choose(dict(sample(16), **{key: value}))

    def test_unassigned_slot_and_repress(self):
        slots, _ = choose(sample(17), page=2)
        pad = Pad(slots)
        pad.axis("rt", 31000)
        self.assertFalse(pad.button("x", True))
        pad.axis("rt", 0)
        self.assertFalse(pad.button("x", True))
        pad.axis("lt", 31000)
        self.assertFalse(pad.button("x", True))
        self.assertFalse(pad.button("x", False))
        self.assertEqual((pad.unbound, pad.serial), (1, 0))
        self.assertEqual(pad.button("x", True)[0].skill, slots[0])

    def test_no_unassigned_projection(self):
        slots, _ = choose(sample(1))
        seat = Seat(slots)
        events = [["axis", "lt", 32000], ["button", "b", True], ["button", "b", False]]
        word, report = seat.take(None, events)
        self.assertEqual(word, 0)
        self.assertIsNone(report["projected_request"])
        self.assertEqual(report["events"], [])
        self.assertEqual(seat.pad.unbound, 1)

    def test_tail_is_explicit(self):
        with self.assertRaises(ValueError):
            bindings([3] + [None] * 15)
        with self.assertRaises(ValueError):
            Pad([None] * 16)
        with self.assertRaises(ValueError):
            Pad([3, None, 5] + [None] * 13)

    def test_profile_pinning(self):
        with TemporaryDirectory() as scratch:
            src = Path(scratch, "input.json")
            cfg = Path(scratch, "selection.json")
            src.write_bytes(json.dumps(sample(16)).encode())
            cfg.write_bytes(b'{"uids":[3,7],"page":1,"class_type":2}')
            digest = sha256(src.read_bytes()).hexdigest()
            args = SimpleNamespace(profile=cfg, catalog=src, catalog_sha256=digest)
            seats, page, info = load_profile(args)
            self.assertEqual(seats, [3, 7])
            self.assertEqual(page, tuple(sample(16)["classes"][1]["keys"]))
            self.assertEqual(info["sha256"], digest)
            self.bad_input(args)

    def bad_input(self, args):
        args.catalog.write_bytes(args.catalog.read_bytes() + b" ")
        with self.assertRaisesRegex(ValueError, "digest"):
            load_profile(args)
        args.catalog_sha256 = None
        with self.assertRaisesRegex(ValueError, "paired"):
            load_profile(args)
        args.catalog_sha256 = sha256(args.catalog.read_bytes()).hexdigest()
        args.profile.write_bytes(b'{"uids":[3,7],"skills":[1],"page":1,"class_type":2}')
        with self.assertRaisesRegex(ValueError, "only"):
            load_profile(args)
        args.profile.write_bytes(b'{"uids":[3,7],"uids":[5,9],"page":1,"class_type":2}')
        with self.assertRaisesRegex(ValueError, "ambiguous"):
            load_profile(args)


class GrowingReader:
    def __init__(self, stream, path, open_file):
        self.stream = stream
        self.path = path
        self.open_file = open_file

    def fileno(self):
        return self.stream.fileno()

    def read(self, amount):
        with self.open_file(self.path, "ab") as writer:
            writer.write(b" ")
        return self.stream.read(amount)


class BoundedInput(unittest.TestCase):
    def test_plain_profile_growing_after_open_is_not_accepted(self):
        from contextlib import contextmanager
        from unittest.mock import patch
        from zenith_pad_command import read

        with TemporaryDirectory() as folder:
            target = Path(folder) / "profile.json"
            target.write_bytes(b'{"uids":[3]}')
            ordinary_open = Path.open

            @contextmanager
            def growing(path, mode="r", *args, **kwargs):
                with ordinary_open(path, mode, *args, **kwargs) as stream:
                    yield GrowingReader(stream, path, ordinary_open) if path == target and mode == "rb" else stream

            with patch.object(Path, "open", growing):
                with self.assertRaisesRegex(ValueError, "size changed"):
                    read(target, 4096)


class PracticeOutput(unittest.TestCase):
    def test_interrupted_file_write_leaves_no_receipt_and_can_retry(self):
        from contextlib import contextmanager, redirect_stdout, redirect_stderr
        from io import StringIO
        from unittest.mock import patch
        from zenith_pad_command import run

        valid = {"source": {"source": "controller-event-replay"}, "frames": [{}],
                 "simultaneous_trigger_rejections": 0, "unprojected_at_end": []}
        open_file = Path.open

        @contextmanager
        def interrupted(path, mode="r", *args, **kwargs):
            with open_file(path, mode, *args, **kwargs) as file:
                class Interrupted:
                    def write(self, text):
                        file.write(text[:3])
                        raise OSError("test: local volume stopped during write")
                yield Interrupted() if mode == "x" else file

        with TemporaryDirectory() as folder, redirect_stdout(StringIO()), redirect_stderr(StringIO()):
            dest = Path(folder) / "result.json"
            args = SimpleNamespace(output=dest)
            with patch("zenith_pad_command.select_mode", return_value=valid):
                with patch.object(Path, "open", interrupted):
                    self.assertEqual(run(args), 2)
                self.assertFalse(dest.exists(), "a failed write published a partial receipt")
                self.assertFalse(list(Path(folder).iterdir()), "an unfinished staging file remained")
                self.assertEqual(run(args), 0)
                self.assertEqual(json.loads(dest.read_text(encoding="utf-8")), valid)
                before = dest.read_bytes()
                self.assertEqual(run(args), 2)
                self.assertEqual(dest.read_bytes(), before)

    def test_concurrent_completed_file_is_never_overwritten(self):
        from contextlib import redirect_stderr, redirect_stdout
        from io import StringIO
        from unittest.mock import patch
        from zenith_pad_command import run
        with TemporaryDirectory() as folder, redirect_stdout(StringIO()), redirect_stderr(StringIO()):
            dest = Path(folder) / "result.json"
            def finish_other(_):
                dest.write_text("other completed result", encoding="utf-8")
                return {"source": {}, "frames": [], "simultaneous_trigger_rejections": 0,
                        "unprojected_at_end": []}
            with patch("zenith_pad_command.select_mode", side_effect=finish_other):
                self.assertEqual(run(SimpleNamespace(output=dest)), 2)
            self.assertEqual(dest.read_text(encoding="utf-8"), "other completed result")


if __name__ == "__main__":
    unittest.main()
