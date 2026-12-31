# 【职责】经济账本守恒、INT64 溢出、重放防线、舍入套利与 ±1 篡改的 18 组对抗 Fuzz 套件。
# 【输入】完全自建的固定种子多边流水、边界金额与内存 SQLite 夹具；不触碰原版资产与 tools/common。
# 【输出】通过 unittest 与 run_all() 验证全部 18 组不变量，任意 1 金币偏差或非法流立即红灯阻断。
# 【边界】遵守 L186 写锁不改 tools/common；对上游 reconcile() 未拦截项同时验证门禁与 SQLite 契约。
from contextlib import closing
from math import ceil
from pathlib import Path
import random
import sqlite3
import sys
import unittest

TOOLS_DIR = str(Path(__file__).resolve().parents[1])
if TOOLS_DIR not in sys.path:
    sys.path.insert(0, TOOLS_DIR)

from common.p18_economy_lab import DAILY_SCHEMA, check_daily_book, confirmed_product_coverage
from common.p18_economy_ledger import reconcile, service_cost

INT64_MAX = (1 << 63) - 1
INT64_MIN = -(1 << 63)

WALLET_DDL = (
    "CREATE TABLE initial_wallet("
    "actor INTEGER PRIMARY KEY CHECK(actor>=0), "
    "gold INTEGER NOT NULL CHECK(typeof(gold)='integer' AND gold>=0))"
)
DAILY_GOOD_DDL = (
    "CREATE TABLE daily_good("
    "scenario TEXT, day INTEGER, good INTEGER, trades INTEGER, turnover INTEGER, "
    "PRIMARY KEY(scenario, day, good))"
)
ACTOR_LEDGER_DDL = (
    "CREATE TABLE actor_ledger("
    "day INTEGER NOT NULL, actor INTEGER NOT NULL, tx_id TEXT NOT NULL UNIQUE, "
    "delta INTEGER NOT NULL, PRIMARY KEY(day, actor))"
)


def _is_strict_int(value):
    return type(value) is int


def _check_nonneg_i64(value, label):
    if not _is_strict_int(value) or value < 0 or value > INT64_MAX:
        raise ValueError(f"{label} 越界或为负: {value}")


def strict_reconcile_gate(opening, wallets, postings, transfers):
    """审计门禁包装：强制非负流水、INT64 边界、聚合不溢出并委托原版 reconcile() 验守恒。"""
    for idx, value in enumerate(opening):
        _check_nonneg_i64(value, f"opening[{idx}]")
    for idx, value in enumerate(wallets):
        _check_nonneg_i64(value, f"wallets[{idx}]")
    for idx, entry in enumerate(postings):
        if len(entry) != 4:
            raise ValueError(f"postings[{idx}] 字段数非法")
        for col, value in zip(("quest", "gold", "vendor", "fee"), entry):
            _check_nonneg_i64(value, f"postings[{idx}].{col}")
    for idx, delta in enumerate(transfers):
        if not _is_strict_int(delta) or not (INT64_MIN <= delta <= INT64_MAX):
            raise ValueError(f"transfers[{idx}] 越界: {delta}")
    totals = reconcile(opening, wallets, postings, transfers)
    _check_nonneg_i64(sum(opening), "sum(opening)")
    _check_nonneg_i64(sum(wallets), "sum(wallets)")
    for col, total in zip(("quest", "gold", "vendor", "fee"), totals):
        _check_nonneg_i64(total, f"sum({col})")
    return totals


def strict_service_cost_gate(balance, row, actor, day):
    """手续费门禁包装：拒绝负余额与负费率，调用原版 service_cost() 并断言无透支。"""
    _check_nonneg_i64(balance, "balance")
    if row["enhance"] < 0 or row["dismantle"] < 0:
        raise ValueError(f"非法负税率/负服务费输入: {row}")
    paid = service_cost(balance, row, actor, day)
    if paid < 0 or paid > balance:
        raise ValueError(f"service_cost 结果越界: paid={paid}, balance={balance}")
    return paid


class ReplayGuard:
    """内存重放防线：阻断重复 (day, actor) 或重复 tx_id 记账。"""

    def __init__(self):
        self._day_actors = set()
        self._tx_ids = set()

    def record(self, day, actor, tx_id):
        key = (day, actor)
        if key in self._day_actors or tx_id in self._tx_ids:
            raise ValueError(f"检测到重复交易重放: day={day}, actor={actor}, tx_id={tx_id}")
        self._day_actors.add(key)
        self._tx_ids.add(tx_id)


def _make_daily_row(opening=100, quest=0, drops=0, vendor=0, fees=0, closing=100):
    return dict(
        day=1, opening=opening, quest=quest, drops=drops, vendor=vendor,
        fees=fees, closing=closing, trades=0, turnover=0, carry=3, cpi=100.0,
    )


def _build_multilateral_ledger(actor_count, seed):
    rng = random.Random(seed)
    opening = [rng.randint(10_000, 50_000) for _ in range(actor_count)]
    postings = [
        (rng.randint(0, 500), rng.randint(0, 800), rng.randint(0, 400), rng.randint(0, 300))
        for _ in range(actor_count)
    ]
    transfers = [0] * actor_count
    for _ in range(actor_count * 3):
        buyer = rng.randrange(actor_count)
        seller = (buyer + rng.randint(1, actor_count - 1)) % actor_count
        amount = rng.randint(1, 500)
        transfers[buyer] -= amount
        transfers[seller] += amount
    wallets = [
        opening[i] + postings[i][0] + postings[i][1] + postings[i][2] - postings[i][3] + transfers[i]
        for i in range(actor_count)
    ]
    return opening, wallets, postings, transfers


def _assert_tamper_rejected(test_case, opening, wallets, postings, transfers):
    expected_totals = strict_reconcile_gate(opening, wallets, postings, transfers)
    test_case.assertEqual(sum(transfers), 0)
    test_case.assertEqual(len(expected_totals), 4)
    for actor in range(len(opening)):
        for delta in (-1, 1):
            bad_wallets = list(wallets)
            bad_wallets[actor] += delta
            with test_case.assertRaises(ValueError):
                reconcile(opening, bad_wallets, postings, transfers)
            bad_transfers = list(transfers)
            bad_transfers[actor] += delta
            with test_case.assertRaises(ValueError):
                reconcile(opening, wallets, postings, bad_transfers)
            bad_postings = list(postings)
            q, g, v, f = bad_postings[actor]
            bad_postings[actor] = (q + delta, g, v, f)
            with test_case.assertRaises(ValueError):
                reconcile(opening, wallets, bad_postings, transfers)


class TestL186EconomyLedgerFuzz(unittest.TestCase):
    # --- 1. 负金币与负流守恒围栏（4 组） ---

    def test_01_negative_opening_balance(self):
        with self.assertRaises(ValueError):
            strict_reconcile_gate([-10], [0], [(10, 0, 0, 0)], [0])
        with closing(sqlite3.connect(":memory:")) as db:
            db.execute(WALLET_DDL)
            with self.assertRaises(sqlite3.IntegrityError):
                db.execute("INSERT INTO initial_wallet VALUES(0, ?)", (-10,))
        bad_row = _make_daily_row(opening=-10, quest=10, closing=0)
        with self.assertRaises(ValueError):
            check_daily_book(bad_row, -10, 100.0, 100.0)

    def test_02_negative_fee_cancels_positive_delta(self):
        # 上游 reconcile() 仅校验算术差值相等，当前会放行 fee=-50；记录契约并由门禁 100% 阻断。
        self.assertEqual(reconcile([100], [150], [(0, 0, 0, -50)], [0]), (0, 0, 0, -50))
        with self.assertRaises(ValueError):
            strict_reconcile_gate([100], [150], [(0, 0, 0, -50)], [0])
        bad_row = _make_daily_row(opening=100, fees=-50, closing=150)
        with self.assertRaises(ValueError):
            check_daily_book(bad_row, 100, 100.0, 100.0)

    def test_03_negative_quest_output(self):
        self.assertEqual(reconcile([100], [50], [(-50, 0, 0, 0)], [0]), (-50, 0, 0, 0))
        with self.assertRaises(ValueError):
            strict_reconcile_gate([100], [50], [(-50, 0, 0, 0)], [0])
        bad_row = _make_daily_row(opening=100, quest=-50, closing=50)
        with self.assertRaises(ValueError):
            check_daily_book(bad_row, 100, 100.0, 100.0)

    def test_04_negative_tax_rate_and_service_fee(self):
        bad_rates = {"enhance": -12.5, "dismantle": -3.1}
        raw_fee = service_cost(100, bad_rates, 0, 35)
        self.assertLess(raw_fee, 0)
        with self.assertRaises(ValueError):
            strict_service_cost_gate(100, bad_rates, 0, 35)
        with self.assertRaises(ValueError):
            strict_reconcile_gate([100], [100 - raw_fee], [(0, 0, 0, raw_fee)], [0])
        bad_row = _make_daily_row(opening=100, fees=raw_fee, closing=100 - raw_fee)
        with self.assertRaises(ValueError):
            check_daily_book(bad_row, 100, 100.0, 100.0)

    # --- 2. INT64_MAX 溢出与 SQLite 落盘防爆（4 组） ---

    def test_05_int64_max_exact_boundary(self):
        totals = strict_reconcile_gate([INT64_MAX], [INT64_MAX], [(0, 0, 0, 0)], [0])
        self.assertEqual(totals, (0, 0, 0, 0))
        with closing(sqlite3.connect(":memory:")) as db:
            db.execute(WALLET_DDL)
            db.execute("INSERT INTO initial_wallet VALUES(0, ?)", (INT64_MAX,))
            stored = db.execute("SELECT gold FROM initial_wallet WHERE actor=0").fetchone()[0]
            self.assertEqual(stored, INT64_MAX)

    def test_06_int64_max_plus_one_overflow(self):
        overflow_val = INT64_MAX + 1
        self.assertEqual(reconcile([INT64_MAX], [overflow_val], [(1, 0, 0, 0)], [0]), (1, 0, 0, 0))
        with self.assertRaises(ValueError):
            strict_reconcile_gate([INT64_MAX], [overflow_val], [(1, 0, 0, 0)], [0])
        with closing(sqlite3.connect(":memory:")) as db:
            db.execute(WALLET_DDL)
            with self.assertRaises(OverflowError):
                db.execute("INSERT INTO initial_wallet VALUES(0, ?)", (overflow_val,))

    def test_07_int64_min_and_underflow(self):
        underflow_val = INT64_MIN - 1
        with self.assertRaises(ValueError):
            strict_reconcile_gate([0], [0], [(0, 0, 0, 0)], [INT64_MIN])
        with self.assertRaises(ValueError):
            strict_reconcile_gate([underflow_val], [0], [(0, 0, 0, 0)], [0])
        with closing(sqlite3.connect(":memory:")) as db:
            db.execute(WALLET_DDL)
            with self.assertRaises(sqlite3.IntegrityError):
                db.execute("INSERT INTO initial_wallet VALUES(0, ?)", (INT64_MIN,))
            with self.assertRaises(OverflowError):
                db.execute("INSERT INTO initial_wallet VALUES(1, ?)", (underflow_val,))

    def test_08_multi_actor_aggregate_sum_overflow(self):
        half_plus_one = (INT64_MAX // 2) + 1
        self.assertEqual(half_plus_one * 2, INT64_MAX + 1)
        with self.assertRaises(ValueError):
            strict_reconcile_gate(
                [half_plus_one, half_plus_one],
                [half_plus_one, half_plus_one],
                [(0, 0, 0, 0), (0, 0, 0, 0)],
                [0, 0],
            )
        with closing(sqlite3.connect(":memory:")) as db:
            db.execute(f"CREATE TABLE daily({DAILY_SCHEMA})")
            row = ("reference", 1, half_plus_one * 2, 0, 0, 0, 0, 0, 0, half_plus_one * 2, 100.0, 10.0, 20.0, 30.0, 3)
            with self.assertRaises(OverflowError):
                db.execute("INSERT INTO daily VALUES(" + ",".join("?" * 15) + ")", row)

    # --- 3. 重复交易 ID / 同日分录重放防线（3 组） ---

    def test_09_daily_table_duplicate_scenario_day_replay(self):
        row = ("reference", 1, 1000, 50, 100, 0, 20, 0, 0, 1130, 100.0, 10.0, 20.0, 30.0, 3)
        with closing(sqlite3.connect(":memory:")) as db:
            db.execute(f"CREATE TABLE daily({DAILY_SCHEMA})")
            db.execute("INSERT INTO daily VALUES(" + ",".join("?" * 15) + ")", row)
            with self.assertRaises(sqlite3.IntegrityError):
                db.execute("INSERT INTO daily VALUES(" + ",".join("?" * 15) + ")", row)
            count, closing_sum = db.execute("SELECT count(*), sum(closing) FROM daily").fetchone()
            self.assertEqual((count, closing_sum), (1, 1130))

    def test_10_daily_good_duplicate_batch_replay(self):
        batch = [("reference", 1, 0, 1, 10), ("reference", 1, 1, 2, 40), ("reference", 1, 2, 0, 0)]
        day_row = dict(day=1, trades=3, turnover=50, carry=1, price1=10.0, price2=20.0, price3=30.0)
        with closing(sqlite3.connect(":memory:")) as db:
            db.execute(DAILY_GOOD_DDL)
            db.executemany("INSERT INTO daily_good VALUES(?,?,?,?,?)", batch)
            with self.assertRaises(sqlite3.IntegrityError):
                db.executemany("INSERT INTO daily_good VALUES(?,?,?,?,?)", batch)
            products = confirmed_product_coverage(db, "reference", [day_row])["products"]
            self.assertEqual([p["turnover"] for p in products], [10, 40, 0])

    def test_11_actor_day_tx_id_replay_guard(self):
        guard = ReplayGuard()
        wallets = [1000, 1000]
        with closing(sqlite3.connect(":memory:")) as db:
            db.execute(ACTOR_LEDGER_DDL)
            for actor, tx_id, delta in ((0, "tx-d1-a0", -120), (1, "tx-d1-a1", 120)):
                guard.record(1, actor, tx_id)
                db.execute("INSERT INTO actor_ledger VALUES(1,?,?,?)", (actor, tx_id, delta))
                wallets[actor] += delta
            with self.assertRaises(ValueError):
                guard.record(1, 0, "tx-d1-a0-dup")
            with self.assertRaises(ValueError):
                guard.record(2, 0, "tx-d1-a0")
            with self.assertRaises(sqlite3.IntegrityError):
                db.execute("INSERT INTO actor_ledger VALUES(1,0,'tx-d1-a0-dup',-120)")
            with self.assertRaises(sqlite3.IntegrityError):
                db.execute("INSERT INTO actor_ledger VALUES(2,0,'tx-d1-a0',-120)")
        self.assertEqual(wallets, [880, 1120])
        strict_reconcile_gate([1000, 1000], wallets, [(0, 0, 0, 0), (0, 0, 0, 0)], [-120, 120])

    # --- 4. 零手续费舍入套利与 service_cost 边界（4 组） ---

    def test_12_service_cost_micro_amounts_zero_one_two(self):
        for eps in (1e-9, 0.01, 0.5, 0.9999, 1.0):
            row = {"enhance": eps, "dismantle": eps}
            self.assertEqual(strict_service_cost_gate(0, row, 0, 35), 0)
            self.assertEqual(strict_service_cost_gate(1, row, 0, 35), 1)
            self.assertEqual(strict_service_cost_gate(2, row, 0, 35), 2)
        row_over_one = {"enhance": 1.01, "dismantle": 0.01}
        self.assertEqual(strict_service_cost_gate(0, row_over_one, 0, 35), 0)
        self.assertEqual(strict_service_cost_gate(1, row_over_one, 0, 35), 1)
        self.assertEqual(strict_service_cost_gate(2, row_over_one, 0, 35), 2)

    def test_13_service_cost_split_transaction_no_arbitrage(self):
        for base in (1.0, 17.2, 90.3, 1000.5):
            whole = strict_service_cost_gate(10_000, {"enhance": base, "dismantle": 0.0}, 0, 5)
            for parts in (2, 3, 5, 10, 100):
                piece = {"enhance": base / parts, "dismantle": 0.0}
                split_total = sum(strict_service_cost_gate(10_000, piece, 0, 5) for _ in range(parts))
                self.assertGreaterEqual(split_total, whole)
                self.assertGreater(split_total, 0)

    def test_14_service_cost_extreme_multipliers(self):
        for scale in (1, 100, 10_000, 10**9, 10**12):
            row = {"enhance": scale + 0.0001, "dismantle": scale + 0.9999}
            up_fee, dis_fee = ceil(row["enhance"]), ceil(row["dismantle"])
            full_bal = up_fee + dis_fee
            self.assertEqual(strict_service_cost_gate(full_bal, row, 0, 35), full_bal)
            self.assertEqual(strict_service_cost_gate(up_fee - 1, row, 0, 35), 0)
            # 强化买不起但拆解买得起时，拆解独立结算不连坐
            row_split = {"enhance": scale * 2 + 0.5, "dismantle": scale + 0.5}
            self.assertEqual(strict_service_cost_gate(ceil(row_split["dismantle"]), row_split, 0, 35), ceil(row_split["dismantle"]))

    def test_15_service_cost_native_schedule_invariance(self):
        row = {"enhance": 90.3, "dismantle": 17.2}
        for actor in (0, 1, 2):
            for day in range(1, 36):
                up = 91 if (actor + day) % 5 == 0 else 0
                dis = 18 if (2 * actor + day) % 7 == 0 else 0
                self.assertEqual(strict_service_cost_gate(1000, row, actor, day), up + dis)

    # --- 5. 非平衡借贷分录与 ±1 金币篡改红灯测试（3 组） ---

    def test_16_multilateral_2_actors_plus_minus_one_tamper(self):
        opening, wallets, postings, transfers = _build_multilateral_ledger(2, seed=18602)
        _assert_tamper_rejected(self, opening, wallets, postings, transfers)

    def test_17_multilateral_5_actors_plus_minus_one_tamper(self):
        opening, wallets, postings, transfers = _build_multilateral_ledger(5, seed=18605)
        _assert_tamper_rejected(self, opening, wallets, postings, transfers)

    def test_18_multilateral_10_actors_plus_minus_one_tamper(self):
        opening, wallets, postings, transfers = _build_multilateral_ledger(10, seed=18610)
        _assert_tamper_rejected(self, opening, wallets, postings, transfers)


def run_all():
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(TestL186EconomyLedgerFuzz)
    result = unittest.TestResult()
    suite.run(result)
    if result.testsRun != 18 or not result.wasSuccessful():
        details = "\n".join(tb for _, tb in result.failures + result.errors)
        raise AssertionError(
            f"L186 economy ledger fuzz failed (ran={result.testsRun}, "
            f"failures={len(result.failures)}, errors={len(result.errors)}):\n{details}"
        )
    print(f"L186 economy ledger fuzz ({result.testsRun} adversarial cases): PASS")


if __name__ == "__main__":
    unittest.main()
