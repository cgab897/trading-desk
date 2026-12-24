"""One test for each limit. Run: python3 risk/test_pre_trade.py"""
import unittest
from types import SimpleNamespace as N
import numpy as np
import pandas as pd
import pre_trade as gate


def account(**k):
    return N(**({"equity": 100_000.0, "peak": 100_000.0, "day_start": 100_000.0, "cash": 100_000.0, "open_risk": 0.0,
                 "silent_hours": 1.0, "frozen": False, "stopped": False, "kill_switch": False} | k))


def order(**k):
    return N(**({"market": "BTC/USD", "bid": 99.9, "ask": 100.0, "stop": 90.0, "quote_age": 1.0, "bars_ok": True,
                 "spreads": [0.001] * 20, "assumed_cost": 0.0035} | k))


class Gate(unittest.TestCase):
    def no(self, words, a=None, o=None):
        got = gate.check(a or account(), o or order())
        self.assertFalse(got.ok, got)
        self.assertEqual(got.qty, 0)
        self.assertIn(words, got.reason)

    def test_normal_size(self):
        got = gate.check(account(), order())
        self.assertTrue(got.ok)
        self.assertAlmostEqual(got.qty * 10, 500)                                   # 0.5% of 100,000 if the stop is hit

    def test_smaller_after_losses(self):
        for equity, share in ((95_001, 1), (95_000, .5), (90_001, .5), (90_000, .25), (85_001, .25)):
            got = gate.check(account(equity=float(equity), day_start=float(equity)), order())
            self.assertAlmostEqual(got.qty * 10 / equity, 0.005 * share, msg=equity)
        self.no("15%", account(equity=85_000.0, day_start=85_000.0))

    def test_stopped_until_restart(self):
        self.no("Only the user", account(stopped=True))

    def test_two_percent_day(self):
        self.no("down 2%", account(equity=98_000.0))
        self.assertTrue(gate.check(account(equity=98_001.0), order()).ok)

    def test_old_prices(self):
        self.no("6 minutes old", o=order(quote_age=6))
        self.no("no time", o=order(quote_age=None))
        self.no("minutes old", o=order(quote_age=float("nan")))
        self.no("minutes old", o=order(quote_age=-5))
        self.no("out of date", o=order(bars_ok=False))
        self.assertTrue(gate.check(account(), order(market="SPY", quote_age=16)).ok)
        self.no("minutes old", o=order(market="SPY", quote_age=21))

    def test_wide_spread(self):
        self.no("5 times its normal", o=order(bid=99.4))
        self.no("wider than the cost", o=order(bid=99.2, spreads=[]))
        self.assertTrue(gate.check(account(), order(bid=99.6)).ok)

    def test_bad_stop_or_quote(self):
        for stop in (None, 0, -5, 99.9, 120, float("nan"), float("inf")):
            self.no("stop", o=order(stop=stop))
        for bid, ask in ((None, 100), (0, 100), (101, 100), (99, float("nan"))):
            self.no("quote", o=order(bid=bid, ask=ask))

    def test_all_stops_together(self):
        self.assertTrue(gate.check(account(open_risk=1500.0), order()).ok)
        self.no("could cost 2%", account(open_risk=1501.0))

    def test_silent_frozen_killed(self):
        self.no("silent", account(silent_hours=2.1))
        self.no("silent", account(silent_hours=None))
        self.no("frozen", account(frozen=True))
        self.no("kill switch", account(kill_switch=True))

    def test_never_spends_more_than_the_cash(self):
        got = gate.check(account(cash=1000.0), order(stop=99.0))
        self.assertLess(got.qty * 100, 1000)
        self.no("account numbers", account(cash=0.0))
        self.no("account numbers", account(equity=float("nan")))

    def test_last_look(self):
        self.assertIsNone(gate.last_look(50, 100, 90, 100_000, 100_000))
        self.assertIsNone(gate.last_look(149, 100, 90, 100_000, 100_000))
        self.assertIn("3 times", gate.last_look(151, 100, 90, 100_000, 100_000))
        self.assertIn("cash", gate.last_look(50, 100, 90, 100_000, 4_000))
        self.assertIn("broken", gate.last_look(float("nan"), 100, 90, 100_000, 100_000))
        self.assertIn("not below", gate.last_look(5, 100, 100, 100_000, 100_000))

    def test_stop_distance_by_hand_and_blind_to_the_future(self):
        n = 30
        df = pd.DataFrame({"open": 100.0, "high": [103.0] * n, "low": [99.0] * n, "close": [100.0] * n})
        got = gate.stop_distance(df)
        self.assertTrue(got[:14].isna().all())                                      # not enough history: no stop, so no trade
        self.assertAlmostEqual(got[14], 8.0)                                        # moves of 4 a day, times 2
        gap = df.copy()
        gap.loc[20, ["high", "low"]] = [111.0, 110.0]                               # a jump counts from the day before
        self.assertAlmostEqual(gate.stop_distance(gap)[20], 2 * (13 * 4 + 11) / 14)
        self.assertTrue(np.allclose(gate.stop_distance(gap)[14:20], 8.0))

    def test_random_nonsense_never_gets_a_big_order(self):
        rng, odd = np.random.default_rng(1), [None, float("nan"), float("inf"), -1.0, 0.0, 1e-9, 1e12]
        some = lambda x: odd[rng.integers(len(odd))] if rng.random() < .1 else float(x * rng.uniform(.97, 1.03))
        allowed = 0
        for _ in range(20_000):
            a = account(equity=some(1e5), peak=some(1.05e5), day_start=some(1e5), cash=some(5e4), open_risk=some(500), silent_hours=some(1))
            o = order(bid=some(99), ask=some(100), stop=some(90), quote_age=some(2), spreads=[])
            try:
                got = gate.check(a, o)
            except TypeError:
                self.fail(f"crashed on {a} {o}")
            if got.ok:
                allowed += 1
                self.assertLessEqual(got.qty * (o.ask - o.stop), a.equity * 0.005 * 1.0001)
                self.assertLessEqual(got.qty * o.ask, a.cash)
        self.assertGreater(allowed, 100)


if __name__ == "__main__":
    unittest.main()
