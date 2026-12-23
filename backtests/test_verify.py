"""Checks that the second checker catches bad evidence. Run: python3 backtests/test_verify.py"""
import contextlib, csv, hashlib, io, unittest
import numpy as np
import run, verify
from test_run import COINS, DIP, Referee, noise


class SecondCheck(Referee):
    def setUp(self):
        super().setUp()
        verify.ROOT = run.ROOT
        self.good = {m: noise(i, days=1812, bounce=0.03) for i, m in enumerate(COINS)}

    def play(self, code, frames, name="x"):
        row, table = super().play(code, frames, name), []
        for m in frames:
            old, new = (hashlib.sha256((run.ROOT / "data" / p / (m.replace("/", "-") + ".csv")).read_bytes()).hexdigest()[:12] for p in ("practice", "exam"))
            table.append(f"| {m} | first | last | 1 | 1 | 0 | {old} | {new} |")
        (run.ROOT / "reports" / "data_check.md").write_text("- Errors: 0\n" + "\n".join(table))
        return row

    def verdict(self, name="2026-12-01-1"):
        with contextlib.redirect_stdout(io.StringIO()) as out:
            code = verify.main(name)
        failed = [line.split("|")[1].strip() for line in out.getvalue().splitlines() if "| FAIL |" in line]
        return code, failed, out.getvalue()

    def edit_log(self, **changes):
        log = run.ROOT / "reports" / "trials.csv"
        rows = list(csv.DictReader(log.read_text().splitlines()))
        rows[-1].update(changes)
        with log.open("w", newline="") as f:
            out = csv.DictWriter(f, run.COLUMNS)
            out.writeheader(), out.writerows(rows)

    def test_honest_pass_is_confirmed(self):
        self.assertEqual(self.play(DIP, self.good, "2026-12-01-1")["verdict"], "PASS")
        code, failed, text = self.verdict()
        self.assertEqual((code, failed), (0, []))
        self.assertRegex(text, r"after the idea was written \(2026-12-01\): \d+ of \d+")

    def test_flattering_the_log_is_caught(self):
        self.play(DIP, self.good, "2026-12-01-1")
        self.edit_log(avg_net_pct="9.99")
        self.assertEqual(self.verdict()[1], ["Practice result can be reproduced within 1%"])

    def test_swapped_prices_are_caught(self):
        self.play(DIP, self.good, "2026-12-01-1")
        file = run.ROOT / "data" / "practice" / "BTC-USD.csv"
        lines = file.read_text().splitlines()
        lines[500] += "0"   # one extra digit in one bar
        file.write_text("\n".join(lines) + "\n")
        self.assertIn("Prices are the ones that passed the data check", self.verdict()[1])

    def test_changing_the_rule_after_the_test_is_caught(self):
        self.play(DIP, self.good, "2026-12-01-1")
        path = run.ROOT / "rules" / "2026-12-01-1.py"
        path.write_text(path.read_text() + "\n# tweak\n")
        self.assertIn("Same rule file as the one tested", self.verdict()[1])

    def test_peeking_is_caught_even_if_the_referee_missed_it(self):
        real, run.sees_future = run.sees_future, lambda *a: None
        try:
            self.play(DIP.replace("df['close'].pct_change() < -0.04", "df['close'].shift(-1) > df['close'] * 1.02"), self.good, "2026-12-01-1")
        finally:
            run.sees_future = real
        self.assertEqual(self.verdict()[1], ["Ignores the future when later prices are scrambled"])

    def test_two_versions_on_the_exam_is_caught(self):
        self.play(DIP, self.good, "2026-12-01-1")
        self.play(DIP.replace("-0.04", "-0.045"), self.good, "2026-12-01-1")
        self.assertIn("Not tuned on the exam", self.verdict()[1])

    def test_the_bar_rises_after_many_more_tries(self):
        self.play(DIP, self.good, "2026-12-01-1")
        log = run.ROOT / "reports" / "trials.csv"
        first = log.read_text().splitlines()[1]
        with log.open("a") as f:
            for i in range(200):
                f.write(first.replace("2026-12-01-1", f"other-{i}").replace(first.split(",")[3], f"{i:012d}") + "\n")
        self.assertIn(f"bar {run.luck_bar(201):.2f}", self.verdict()[2])


for name in [n for n in dir(Referee) if n.startswith("test_")]:   # those belong to test_run.py
    setattr(SecondCheck, name, None)
del Referee

if __name__ == "__main__":
    unittest.main()
