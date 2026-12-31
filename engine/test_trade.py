"""Checks the paper desk against the backtest and against each limit. Run: python3 engine/test_trade.py"""
import contextlib, io, sys, unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace as N
sys.path[:0] = [str(Path(__file__).resolve().parent.parent / d) for d in ("engine", "backtests")]
import trade, run
import pre_trade as gate
from test_run import COINS, DIP, Referee, noise

RULE = DIP.replace("pd.Series(False, index=df.index)", "df['close'].pct_change() > 0.05").replace("MAX_DAYS = 2", "MAX_DAYS = 4")
LOOSE = {"ALL_STOPS": 1e9, "STEPS": (), "DAY_LOSS": 9.0, "RISK": 0.0001, "SILENT_HOURS": 99}


class Replay:
    """Plays saved days back as if they were live, once a day just after midnight."""
    def __init__(self, frames, spread=0.0, depth=float("inf")):
        self.frames, self.spread, self.depth, self.i, self.age = frames, spread, depth, 0, 0

    def at(self, m, i, minute):
        return datetime.fromisoformat(self.frames[m]["date"][i]).replace(tzinfo=timezone.utc, minute=minute)

    def books(self, markets):
        out = {}
        for m in markets:
            mid = self.frames[m]["open"][self.i]
            bid, ask = mid * (1 - self.spread / 2), mid * (1 + self.spread / 2)
            out[m] = N(bid=bid, ask=ask, bids=[(bid, self.depth)], asks=[(ask, self.depth)], time=self.at(m, self.i, 5) - timedelta(minutes=self.age))
        return out

    def bars(self, m, since, now):
        df = self.frames[m]
        return [(self.at(m, k, 10), df["open"][k], df["low"][k]) for k in range(max(0, self.i - 8), self.i) if self.at(m, k, 10) >= since]

    def history(self, markets):
        return {m: self.frames[m].iloc[:self.i].reset_index(drop=True) for m in markets}


class Desk(Referee):
    def setUp(self):
        super().setUp()
        (run.ROOT / "rules" / "r.py").write_text(RULE)
        self.king, self.kept, self.ice = ("r", run.load_rule(run.ROOT / "rules" / "r.py")[1]), {k: getattr(gate, k) for k in LOOSE}, False
        self.real, trade.frozen, trade.ledger = (trade.frozen, trade.ledger), lambda rows: self.ice, lambda: []

    def tearDown(self):
        trade.frozen, trade.ledger = self.real
        self.limits(self.kept)
        super().tearDown()

    def limits(self, values):
        for k, v in values.items():
            setattr(gate, k, v)

    def play(self, feed, first, last, state=None, **more):
        state, rows, notes = state or trade.fresh(), [], []
        for feed.i in range(first, last):
            desk = trade.Desk(state, feed.at(COINS[0], feed.i, 5), feed, self.king)
            with contextlib.redirect_stdout(io.StringIO()):
                notes += desk.step(**more)
            rows += [r for r in desk.rows]
        return state, [r for name, _, r in rows if name == "trades.csv"], [r for name, _, r in rows if name == "gate.csv"], notes

    def signal_day(self, frames, after=30):
        """A day on which at least one market has a fresh buy signal."""
        return next(i for i in range(after, 400) if any(f["close"][i - 1] / f["close"][i - 2] - 1 < -0.04 for f in frames.values()))

    def test_same_trades_as_the_backtest(self):
        self.limits(LOOSE)
        frames, n = {m: noise(i + 50, days=500) for i, m in enumerate(COINS)}, 0
        _, sold, _, _ = self.play(Replay(frames), 1, 500)
        mine = {(r["market"], r["buy_day"]): r for r in sold}
        rule, _ = run.load_rule(run.ROOT / "rules" / "r.py")
        for m, df in frames.items():
            for buy, sell, profit, _ in run.trades_for(m, df, rule, 0)[1]:
                if sell >= 499:
                    continue
                r, n = mine.pop((m, df["date"][buy])), n + 1
                self.assertEqual(r["sell_day"], df["date"][sell], (m, buy))
                c = run.cost(m)
                gross = (profit.sum() + 1) * (1 + c) / (1 - c) * (1 - (c - 0.0025) if r["exit_reason"] == "stop" else 1)
                self.assertAlmostEqual(float(r["sell_price"]) / float(r["buy_price"]), gross, places=6)
        self.assertGreater(n, 100)
        self.assertGreater(sum(r["exit_reason"] == "stop" for r in sold), 5)
        self.assertEqual([k for k in mine if mine[k]["sell_day"] < frames["BTC/USD"]["date"][498]], [])      # and no extra trades

    def test_money_adds_up(self):
        self.limits({"SILENT_HOURS": 99})
        frames = {m: noise(i + 50, days=400) for i, m in enumerate(COINS)}
        state, sold, _, _ = self.play(Replay(frames, spread=0.002), 1, 400)
        profit = sum(float(r["qty"]) * (float(r["sell_price"]) - float(r["buy_price"])) - float(r["fees_usd"]) for r in sold)
        still = sum(p["qty"] * p["buy_price"] * 1.0025 for p in state["positions"].values())
        self.assertGreater(len(sold), 50)
        self.assertAlmostEqual(state["cash"], trade.START + profit - still, delta=1)

    def test_a_crash_is_cut_off_at_15_percent(self):
        self.limits({"SILENT_HOURS": 99})
        frames = {m: noise(i, days=400) for i, m in enumerate(COINS)}
        for f in frames.values():                                          # every other day falls 6%, so the rule keeps buying losers
            fall = [0.94 if k % 2 else 0.985 for k in range(400)]
            f["close"] = 100 * __import__("numpy").cumprod(fall)
            f["open"] = f["close"].shift(1).fillna(100)
            f["high"], f["low"] = f[["open", "close"]].max(axis=1), f[["open", "close"]].min(axis=1)
        state, sold, asked, notes = self.play(Replay(frames, spread=0.001), 1, 400)
        self.assertTrue(state["stopped"])
        self.assertEqual(state["positions"], {})
        self.assertTrue(0.82 < state["cash"] / state["peak"] <= 0.8501, state["cash"])
        self.assertIn("Only the user can restart", " ".join(notes))
        self.assertIn("stopped after a 15% fall", asked[-1]["reason"])
        sizes = [float(r["share_of_account"]) for r in asked if r["answer"] == "yes"]
        self.assertLess(sizes[-1], sizes[0] * 0.5)                          # and trades shrank on the way down

    def one_try(self, prepare=None, **more):
        frames = {m: noise(i, days=400) for i, m in enumerate(COINS)}
        feed, day, state = Replay(frames, spread=0.001), self.signal_day(frames), trade.fresh()
        state["last_run"] = (feed.at(COINS[0], day, 5) - timedelta(hours=1)).isoformat()
        if prepare:
            prepare(state, feed)
        state, _, asked, notes = self.play(feed, day, day + 1, state, **more)
        return state, asked, " ".join(notes)

    def test_each_way_to_be_refused(self):
        state, asked, _ = self.one_try()
        self.assertEqual((asked[0]["answer"], len(state["positions"]) > 0), ("yes", True))
        for words, prepare, more in (
                ("silent", lambda s, f: s.update(last_run=(datetime.fromisoformat(s["last_run"]) - timedelta(hours=2)).isoformat()), {}),
                ("kill switch", None, {"stop_file": True}),
                ("minutes old", lambda s, f: setattr(f, "age", 9), {}),
                ("almost nothing on offer", lambda s, f: setattr(f, "depth", 0.01), {}),
                ("wider than the cost", lambda s, f: setattr(f, "spread", 0.02), {}),
                ("out of date", lambda s, f: setattr(f, "history", lambda ms: {m: f.frames[m].iloc[:f.i - 1] for m in ms}), {}),
                ("frozen", lambda s, f: setattr(self, "ice", True), {})):
            state, asked, _ = self.one_try(prepare, **more)
            self.assertEqual(state["positions"], {}, words)
            self.assertTrue(asked and all(r["answer"] == "no" and words in r["reason"] for r in asked), (words, asked))
        self.ice = False

    def test_thin_book_gives_a_smaller_trade(self):
        state, _, _ = self.one_try(lambda s, f: setattr(f, "depth", 3.0))
        self.assertTrue(all(abs(p["qty"] - 3.0) < 1e-9 for p in state["positions"].values()))

    def test_walks_the_book(self):
        self.assertEqual(trade.take([(100, 1), (101, 1), (110, 9)], 3, 105), (2.0, 100.5))
        self.assertEqual(trade.take([(100, 1), (90, 1)], 2), (2.0, 95.0))
        self.assertEqual(trade.take([], 2), (0.0, 0.0))

    def test_late_runs_do_not_buy_and_a_swapped_rule_is_refused(self):
        frames = {m: noise(i, days=400) for i, m in enumerate(COINS)}
        feed = Replay(frames)
        feed.i = self.signal_day(frames)
        desk = trade.Desk(trade.fresh(), feed.at(COINS[0], feed.i, 5) + timedelta(hours=3), feed, self.king)
        with contextlib.redirect_stdout(io.StringIO()):
            desk.step()
        self.assertEqual((desk.rows, desk.s["positions"]), ([], {}))
        self.king = ("r", "0" * 12)
        state, _, notes = self.one_try()
        self.assertEqual(state["positions"], {})
        self.assertIn("not the version in playbook.md", notes)

    def test_market_hours(self):
        t = lambda text: datetime.fromisoformat(text + "+00:00")
        self.assertEqual(trade.session("BTC/USD", t("2026-12-25T00:05:00"))[::2], ("2026-12-25", "2026-12-24"))
        self.assertIsNone(trade.session("SPY", t("2026-12-25T15:00:00")))                 # Christmas
        self.assertIsNone(trade.session("SPY", t("2026-12-28T14:40:00")))                 # open, but the late quotes are not
        self.assertEqual(trade.session("SPY", t("2026-12-28T15:00:00"))[::2], ("2026-12-28", "2026-12-24"))
        self.assertIsNone(trade.session("SPY", t("2026-12-24T18:30:00")))                 # half day, shut at 13:00

    def test_nothing_here_can_send_an_order(self):
        for file in Path(__file__).resolve().parent.parent.rglob("*.py"):
            if file.name != "test_trade.py":
                self.assertNotRegex(file.read_text(), r"paper-api|api\.alpaca\.markets|/v2/orders|method\s*=\s*[\"'](POST|DELETE|PATCH|PUT)", file.name)


for name in [n for n in dir(Referee) if n.startswith("test_")]:   # those belong to test_run.py
    setattr(Desk, name, None)
del Referee

if __name__ == "__main__":
    unittest.main()
