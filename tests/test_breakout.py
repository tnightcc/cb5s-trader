"""不依赖行情文件的时序、成本和再入场回归测试。"""
import unittest
from types import SimpleNamespace
from unittest.mock import Mock

import settings as S
from src.breakout import Tape, ExitRule, exit_trigger, retest_level
from src.broker import PaperBroker
from src.engine import Engine
from src.feed import Bar, Tick, sec_to_hhmmss
from src.risk import PaperPortfolio, RiskManager
from src.store import Store
from src.strategy import burst_ratio
from tools.breakout_study import decisions


def bar(sec, price, vol=5):
    return Bar(sec, sec_to_hhmmss(sec), price, price, price, price, vol, price * vol * 10)


class BreakoutTest(unittest.TestCase):
    def test_baseline_excludes_current_bar(self):
        bars = [bar(i * 3, 130, 20) for i in range(20)]
        bars.append(bar(60, 130, 60))
        self.assertEqual(burst_ratio(bars, 20), 3)
        bars[-1].vol = 59
        self.assertIsNone(burst_ratio(bars, 20))

    def test_retest_requires_a_second_cross(self):
        bars = [bar(0, 100.3)] + [bar(i * 3, 100) for i in range(1, 10)]
        bars.append(bar(30, 100.1))
        self.assertEqual(retest_level(bars, 10, [(0, 100)]), (100, 0))
        bars[-2].close = 100.1
        self.assertEqual(retest_level(bars, 10, [(0, 100)]), (None, None))

    def test_no_same_bar_fill_and_no_gap_fill(self):
        tape = Tape([bar(60, 100), bar(63, 101, 0), bar(66, 102), bar(69, 100),
                     bar(72, 100, 0), bar(75, 99)])
        labels, outcomes = tape.measure({"sec": 60, "level": 99})
        self.assertEqual(labels["entry_sec"], 66)
        hard = next(row for row in outcomes if row["rule"] == "hard3")
        self.assertEqual((hard["trigger_sec"], hard["exit_sec"], hard["exit_ref"]), (72, 75, 99))
        self.assertEqual(Tape([bar(7200, 99)]).measure({"sec": 7194, "level": 100}), ({}, []))

    def test_failure_requires_two_adjacent_closes(self):
        rule = ExitRule("test", 180, failure=True)
        path = [bar(3, 100.1), bar(6, 99.9), bar(12, 99.9)]
        self.assertEqual(exit_trigger(path, 100, rule), (183, "time"))
        self.assertEqual(exit_trigger(path + [bar(15, 99.8)], 100, rule), (18, "failure"))

    def test_exit_cooldown_and_reentry_limits(self):
        def event(n, sec, level, reason):
            return (n, dict(sec=sec, code="A", level=level, price=130, kind="A",
                            amount=100000, entry_sec=sec + 3),
                    {"test": dict(exit_sec=sec + 12, reason=reason)})
        rows = [event(1, 300, 128, "failure"), event(2, 330, 129, "time"),
                event(3, 1230, 128.05, "time"), event(4, 1260, 129, "time"),
                event(5, 1290, 127, "time")]
        statuses = [s for _, _, s in decisions(rows[::-1], "test")]
        self.assertEqual(statuses, ["traded", "cooldown", "same_level", "traded", "daily_limit"])

    def test_costs_match_and_hard_stop_cools_down(self):
        account = PaperBroker()
        store = Store(":memory:")
        self.addCleanup(store.close)
        risk = RiskManager(account, store)
        sig = SimpleNamespace(code="A", side="BUY", t="09:40:00", sec=600, price=130, reason="test")
        risk.enter(sig, {"A": 130})
        risk.exit("A", 129.12, "09:41:00", "硬止损")
        self.assertTrue(risk.in_cooldown("A"))
        row = store.today_trades()[0]
        self.assertAlmostEqual(row[4], account.cash() - S.INIT_CASH)
        self.assertAlmostEqual(row[4], account.realized)
        pf = PaperPortfolio()
        pf.buy(sig, 130)
        pf.close("A", bar(660, 129.12), 129.12, "斜率20止损")
        self.assertEqual(pf.cooldown["A"], 660 + S.COOLDOWN_MINUTES * 60)
        self.assertAlmostEqual(row[5], pf.trades[0].pnl_pct)

    def test_replay_does_not_see_later_prices(self):
        store = Store(":memory:")
        self.addCleanup(store.close)
        engine = Engine(["A", "B"], PaperBroker(), store, Mock(), quiet=True)
        def tick(sec, price):
            return Tick(0, sec_to_hhmmss(sec), price, 1, price * 10, "B", sec)
        engine.run_replay({"A": [tick(300, 100), tick(303, 100)],
                           "B": [tick(300, 100), tick(303, 120)]}, {"A": 100, "B": 100})
        self.assertEqual(engine.board.series[0], (300, 0))
        self.assertAlmostEqual(engine.board.series[1][1], 0.1)
