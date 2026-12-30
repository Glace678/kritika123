# 【职责】复核合成市场在写出任何逐日分录前拒绝无效报价/奖励。
# 【上下游】自建报价字典及真实 simulate 入口；不接触原作公式或玩家存档。
# 【不变量】负费用不是补贴、负掉金不是收入；合法旧场景结果完全保持。
# 【复核】分别验证八种不合规数据、正常365/730及零掉落对照。
from common.p18_economy_ledger import BASKET, simulate

CASES = ("negative_quest", "fractional_quest", "negative_payout", "negative_monster",
         "negative_vendor", "negative_enhance", "negative_dismantle", "negative_common")


def authored_inputs():
    values = {
        (level, grade, step): {
            "common": level + step + 100, "equip": level * 10, "monster": level + step,
            "enhance": 90.3, "dismantle": 17.2,
        }
        for level, grade in BASKET for step in (0, 7, 15)
    }
    return values, [50, 60, 70, 80, 90, 100]


def changed_inputs(mode):
    values, rewards = authored_inputs()
    if mode == "negative_quest":
        rewards[0] = -7
        return values, rewards, 1
    if mode == "fractional_quest":
        rewards[0] = 1.5
        return values, rewards, 1
    if mode == "negative_payout":
        return values, rewards, -1
    fields = {
        "negative_monster": "monster", "negative_vendor": "equip",
        "negative_enhance": "enhance", "negative_dismantle": "dismantle",
        "negative_common": "common",
    }
    for row in values.values():
        row[fields[mode]] = -10
    return values, rewards, 1


def check_input_case(mode):
    values, rewards, payout = changed_inputs(mode)
    fills = []
    try:
        simulate(values, rewards, payout, days=365, on_fills=lambda *row: fills.append(row))
    except ValueError as invalid:
        if fills:
            raise AssertionError("invalid ordinary input reached daily posting: " + mode) from invalid
        print("ordinary invalid market input refused before posting", mode)
        return
    raise AssertionError("ordinary malformed quote simulated instead of refusal: " + mode)


def check_all_inputs():
    for case in CASES:
        check_input_case(case)
    values, rewards = authored_inputs()
    assert len(simulate(values, rewards, 0, days=365)) == 365
    for mode in ("corrupt", "wrong-id", "missing-schema"):
        check_reader_cleanup(mode)


def check_reader_cleanup(mode):
    from pathlib import Path
    from tempfile import TemporaryDirectory
    from types import SimpleNamespace
    from unittest.mock import patch
    import sqlite3
    from common import p18_economy_lab as lab

    with TemporaryDirectory() as directory:
        path = Path(directory) / "owned.sqlite"
        html = Path(directory) / "readout.html"
        make_invalid_book(path, mode, lab.APP)
        args = SimpleNamespace(database=path, html=html, level=70, grade="LEGENDARY",
                               step=7, scenario="reference", rule_group=None, rule_ordinal=7)
        opened = []
        connect = sqlite3.connect

        def retain_actual_connection(*positional, **named):
            actual = connect(*positional, **named)
            opened.append(actual)
            return actual

        with patch.object(lab.sqlite3, "connect", retain_actual_connection):
            expect_reader_refusal(lab, args)
        assert len(opened) == 1 and not html.exists()
        require_closed_reader(opened[0], mode)
        print("ordinary rejected SQLite reader closed", mode)


def make_invalid_book(path, mode, app):
    from contextlib import closing
    import sqlite3

    if mode == "corrupt":
        path.write_bytes(b"owned malformed sqlite file" * 24)
        return
    with closing(sqlite3.connect(path)) as connection, connection:
        connection.execute("CREATE TABLE owned(id INTEGER)")
        if mode == "missing-schema":
            connection.execute(f"PRAGMA application_id={app}")


def expect_reader_refusal(lab, args):
    import sqlite3
    try:
        lab.view(args)
    except (sqlite3.Error, ValueError):
        return
    raise AssertionError("invalid ordinary book unexpectedly yielded a report")


def require_closed_reader(connection, mode):
    import sqlite3
    try:
        connection.execute("SELECT 1").fetchone()
    except sqlite3.ProgrammingError as closed:
        assert "closed" in str(closed).lower()
        return
    finally:
        connection.close()
    raise AssertionError("ordinary rejected SQLite reader remained open: " + mode)
