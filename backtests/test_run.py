"""Checks that the referee cannot be fooled. Run: python3 backtests/test_run.py"""
import subprocess, sys, tempfile, unittest
from pathlib import Path
import numpy as np
import pandas as pd
sys.path.insert(0, str(Path(__file__).parent))
import run

HEAD = '"""Test rule."""\nimport numpy as np\nimport pandas as pd\n'
COINS = ["BTC/USD", "ETH/USD", "LTC/USD", "XRP/USD"]


def prices(closes, start="2022-01-01", opens=None):
    closes = np.asarray(closes, float)
    opens = np.concatenate([[closes[0]], closes[:-1]]) if opens is None else np.asarray(opens, float)
    return pd.DataFrame({"date": pd.date_range(start, periods=len(closes)).strftime("%Y-%m-%d"), "open": opens,
                         "high": np.maximum(opens, closes), "low": np.minimum(opens, closes), "close": closes, "volume": 1.0})


def noise(seed, days=1700, bounce=0.0):
    """A random walk. With bounce, a day down over 4% really is followed by a rise."""
    rng, change = np.random.default_rng(seed), []
    for _ in range(days):
        change.append(rng.normal(0, 0.03) + (bounce if change and change[-1] < -0.04 else 0))
    return prices(100 * np.exp(np.cumsum(change)))


DIP = (HEAD + f"MARKETS = {COINS}\nMAX_DAYS = 2\ndef enter(df):\n    return df['close'].pct_change() < -0.04\n"
       "def leave(df, t):\n    return pd.Series(False, index=df.index)\n")


class Referee(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        run.ROOT = Path(self.tmp.name)
        for d in ("rules", "reports", "data/practice", "data/exam"):
            (run.ROOT / d).mkdir(parents=True)
        (run.ROOT / "lessons.md").write_text("")

    def tearDown(self):
        self.tmp.cleanup()

    def play(self, code, frames, name="x"):
        (run.ROOT / "rules" / f"{name}.py").write_text(code)
        for m, df in frames.items():
            for part, keep in (("practice", df["date"] < run.EXAM_START), ("exam", df["date"] >= run.EXAM_START)):
                df[keep].to_csv(run.ROOT / "data" / part / (m.replace("/", "-") + ".csv"), index=False)
        out, sys.stdout = sys.stdout, open("/dev/null", "w")
        try:
            run.main(name)
        finally:
            sys.stdout.close()
            sys.stdout = out
        return pd.read_csv(run.ROOT / "reports" / "trials.csv").fillna("").iloc[-1]

    def test_trade_worked_out_by_hand(self):
        # Signal at the close of day 1. Buy at day 2's open (100), sell at day 4's open (110).
        # 20 quiet days first, so there is a stop. It is far below: 2 times the average move of 14 days.
        df = prices([90] * 20 + [90, 95, 104, 108, 111, 50], opens=[90] * 20 + [90, 90, 100, 105, 110, 111])
        df[["high", "low"]] = np.column_stack([df["high"] + 5, df["low"] - 5])
        rule = type("R", (), {"MAX_DAYS": 2, "enter": staticmethod(lambda d: d["close"] == 95),
                              "leave": staticmethod(lambda d, t: d["close"] < 0)})
        _, done, _ = run.trades_for("BTC/USD", df, rule, 0)
        self.assertEqual([(d[0], d[1]) for d in done], [(22, 24)])
        self.assertAlmostEqual(done[0][2].sum(), 110 * 0.9965 / (100 * 1.0035) - 1, places=12)

    def test_stop_worked_out_by_hand(self):
        # Every quiet day moves 4, so the stop is 8 below the buy at 100.
        rule = type("R", (), {"MAX_DAYS": 3, "enter": staticmethod(lambda d: pd.Series(d.index == 19)),
                              "leave": staticmethod(lambda d, t: d["close"] < 0)})

        def sold(lows, opens=(100, 100, 100, 100, 100)):
            df = pd.DataFrame({"date": pd.date_range("2022-01-01", periods=25).strftime("%Y-%m-%d"), "open": [100.0] * 20 + list(opens),
                               "high": 102.0, "low": [98.0] * 20 + list(lows), "close": 100.0, "volume": 1})
            buy, sell, profit, _ = run.trades_for("BTC/USD", df, rule, 0)[1][0]
            return sell - buy, (profit.sum() + 1) * 1.0035 / 0.9965 * 100
        for lows, opens, days, price in (((98, 98, 98, 98, 98), (100,) * 5, 3, 100),          # never touched
                                         ((98, 92, 98, 98, 98), (100,) * 5, 1, 92),           # touched on day 2
                                         ((91, 98, 98, 98, 98), (100,) * 5, 0, 92),           # touched on the day it was bought
                                         ((98, 80, 98, 98, 98), (100, 85, 100, 100, 100), 1, 85),   # the price jumped past it
                                         ((98, 98, 98, 50, 98), (100,) * 5, 3, 100)):         # sold at that day's open, before the fall
            got = sold(lows, opens)
            self.assertEqual(got[0], days)
            self.assertAlmostEqual(got[1], price, places=9)

    def test_costs_and_luck_bar(self):
        self.assertEqual([run.cost(s) for s in ("SPY", "BTC/USD", "DOGE/USD")], [0.001, 0.0035, 0.0125])
        self.assertTrue(all(run.cost(c) >= (0.0125 if c in run.MEME else 0.0035) for c in run.COINS))      # measured costs only ever add
        self.assertGreater(run.cost("AVAX/USD"), 0.006)
        self.assertEqual([round(run.luck_bar(n), 2) for n in (1, 1000)], [3.0, 3.88])

    def test_planted_edge_passes_practice_and_noise_fails(self):
        self.assertIn(self.play(DIP, {m: noise(i, bounce=0.03) for i, m in enumerate(COINS)})["verdict"], ("PASS", "WAIT"))
        self.assertEqual(self.play(DIP, {m: noise(i) for i, m in enumerate(COINS)}, "y")["verdict"], "REJECT")

    def test_peeking_rules_are_caught(self):
        frames = {m: noise(i) for i, m in enumerate(COINS)}
        for old, new in (("df['close'].pct_change() < -0.04", "df['close'].shift(-1) > df['close']"),
                         ("df['close'].pct_change() < -0.04", "df['close'] < df['close'].mean()"),
                         ("pd.Series(False, index=df.index)", "df['close'].shift(-1) < df['close']")):
            row = self.play(DIP.replace(old, new), frames)
            self.assertEqual(row["verdict"], "INVALID")
            self.assertIn("sees the future", row["why"])

    def test_rules_cannot_reach_outside(self):
        for bad in ("import os\n", "x = pd.read_csv('data/exam/BTC-USD.csv')\n", "x = open('a')\n", "x = np.load('a')\n"):
            self.assertEqual(self.play(DIP + bad, {m: noise(1) for m in COINS})["verdict"], "INVALID")

    def test_exam_stays_shut_unless_practice_passes(self):
        opened, real = [], run.load_prices
        run.load_prices = lambda part, markets: (opened.append(part), real(part, markets))[1]
        try:
            self.play(DIP, {m: noise(i) for i, m in enumerate(COINS)})
        finally:
            run.load_prices = real
        self.assertEqual(opened, ["practice"])

    def test_exam_loss_rejects(self):
        frames = {}
        for i, m in enumerate(COINS):
            good = noise(i, days=1765, bounce=0.03)
            tail = good["close"][1764] * np.cumprod(np.where(np.arange(60) % 3 == 0, 0.94, 0.99))
            frames[m] = prices(np.concatenate([good["close"], tail]))
        row = self.play(DIP, frames)
        self.assertEqual((row["verdict"], row["why"]), ("REJECT", "lost money on the exam after costs"))

    def test_every_try_counts_once_and_rows_cannot_vanish(self):
        frames = {m: noise(i) for i, m in enumerate(COINS)}
        self.play(DIP, frames)
        self.assertEqual(self.play(DIP, frames)["tries"], 1)
        self.assertEqual(self.play(DIP.replace("-0.04", "-0.05"), frames)["tries"], 2)
        git = lambda *a: subprocess.run(["git", "-C", str(run.ROOT), "-c", "user.name=t", "-c", "user.email=t@t",
                                         "-c", "commit.gpgsign=false", *a], check=True, capture_output=True)
        git("init"), git("add", "reports/trials.csv"), git("commit", "-m", "x")
        log = run.ROOT / "reports" / "trials.csv"
        log.write_text("\n".join(log.read_text().splitlines()[:-1]) + "\n")
        with self.assertRaises(SystemExit):
            self.play(DIP, frames)


if __name__ == "__main__":
    unittest.main()
