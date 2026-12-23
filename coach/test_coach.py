"""Checks that the Coach's scripts cannot be fooled. Run: python3 coach/test_coach.py"""
import contextlib, csv, io, json, sys, unittest
from pathlib import Path
import pandas as pd
sys.path[:0] = [str(Path(__file__).resolve().parent), str(Path(__file__).resolve().parent.parent / "backtests")]
import autopsy, check_challenger, next_focus, promote, run, weekly
from test_run import COINS, DIP, HEAD, Referee, noise, prices

PLAYBOOK = "# Playbook\n\n## Champion\nNone yet.\n\n## Accepted rules\nNone yet.\n"
OLD, NEW = "2026-12-01-1", "2027-01-17-c1"
RARE = DIP.replace("-0.04", "-0.055")            # same bounce, but it waits for a bigger drop


def quiet(job, *a):
    with contextlib.redirect_stdout(io.StringIO()) as out:
        code = job(*a)
    return code, out.getvalue()


class Coach(Referee):
    def setUp(self):
        super().setUp()
        (run.ROOT / "playbook.md").write_text(PLAYBOOK)
        for d in ("journal", "reports/skeptic", "reports/ideas"):
            (run.ROOT / d).mkdir()

    def trades(self, rows):
        with (run.ROOT / "journal" / "trades.csv").open("w", newline="") as f:
            out = csv.DictWriter(f, autopsy.COLUMNS)
            out.writeheader(), out.writerows(rows)

    def trade(self, n, **more):
        return {"trade_id": n, "rule": OLD, "rule_hash": "x", "market": "BTC/USD", "signal_day": "2026-12-01", "buy_day": "2026-12-02",
                "buy_price": 100, "sell_day": "2026-12-04", "sell_price": 110, "qty": 2, "fees_usd": 1, "exit_reason": "time"} | more

    def market(self):
        days = pd.DataFrame({"date": ["2026-12-01", "2026-12-02", "2026-12-03", "2026-12-04"], "open": [99, 100, 105, 110.0],
                             "high": [99, 106, 112, 111], "low": [98, 95, 104, 109], "close": [99, 105, 110, 110], "volume": 1})
        for part, df in (("practice", days[:0]), ("exam", days)):
            df.to_csv(run.ROOT / "data" / part / "BTC-USD.csv", index=False)

    def accepted(self, idea, code, frames, verdict="[ACCEPTED]"):
        result = self.play(code, frames, idea)
        (run.ROOT / "reports" / "skeptic" / f"{idea}.md").write_text(f"{verdict} {idea}\n")
        (run.ROOT / "reports" / "skeptic" / f"{idea}-checks.md").write_text("HARD CHECKS: PASS\n")
        return result

    # autopsy
    def test_asleep_under_20_trades(self):
        self.market()
        self.trades([self.trade(n) for n in range(19)])
        self.assertIn("ASLEEP: 19 of 20", quiet(autopsy.main, "2026-12-04")[1])
        self.assertIn("ASLEEP", quiet(weekly.main, "2026-12-06")[1])
        self.assertFalse((run.ROOT / "journal" / "2026-12-04.md").exists())

    def test_hand_worked_trade(self):
        self.market()
        f = autopsy.facts(self.trade(1, buy_price=101.0, sell_price=109.0, qty=2.0, fees_usd=1.0))
        self.assertAlmostEqual(f["net"], (218 - 1) / 202 - 1)
        self.assertAlmostEqual(f["buy_gap"], 0.01)
        self.assertAlmostEqual(f["sell_gap"], 1 - 109 / 110)
        self.assertAlmostEqual(f["gap"], f["net"] - (110 * 0.9965 / (100 * 1.0035) - 1))
        self.assertAlmostEqual(f["worst"], 95 / 101 - 1)
        self.assertAlmostEqual(f["best"], 112 / 101 - 1)
        self.assertAlmostEqual(f["around"], 0.10)
        self.assertEqual(f["held"], 2)

    def test_journal_flags_bad_fills_and_keeps_its_lesson(self):
        self.market()
        self.trades([self.trade(n, buy_price=102.0) for n in range(20)])
        self.assertIn("Fill check: TOO FAR APART", quiet(autopsy.main, "2026-12-04")[1])
        file = run.ROOT / "journal" / "2026-12-04.md"
        file.write_text(file.read_text().replace(autopsy.WAITING, "LESSON late-fills: x"))
        quiet(autopsy.main, "2026-12-04")
        self.assertIn("LESSON late-fills", file.read_text())

    def test_ten_coins_on_one_day_are_one_result(self):
        same = [{"day": "2026-12-04", "net": 0.05 + n / 1000} for n in range(10)]
        self.assertEqual(autopsy.sure(same, "net"), 0.0)
        self.assertGreater(autopsy.sure([f | {"day": n} for n, f in enumerate(same)], "net"), 3)

    def test_nonsense_trades_stop_everything(self):
        for bad in ({"signal_day": "2026-10-01", "buy_day": "2026-10-02"}, {"buy_price": 0}, {"sell_day": "2026-12-01"}, {"buy_day": "2026-12-01"}):
            self.trades([self.trade(1, **bad)])
            self.assertRaises(SystemExit, autopsy.closed_trades)
        self.trades([self.trade(1), self.trade(1)])
        self.assertRaises(SystemExit, autopsy.closed_trades)

    # promotion
    def test_first_champion_then_better_then_freeze(self):
        good = {m: noise(i, days=1950, bounce=0.03) for i, m in enumerate(COINS)}
        self.assertEqual(self.accepted(OLD, RARE, good)["verdict"], "PASS")
        self.assertIn("PROMOTED", quiet(promote.main, OLD, "2027-01-03")[1])
        self.assertEqual(promote.champion()[0], OLD)
        self.accepted(NEW, DIP, good)
        rows = (run.ROOT / "reports" / "challengers.csv").read_text()
        code, text = quiet(promote.main, NEW, "2027-01-08")                       # five days later: too soon
        self.assertEqual((code, promote.champion()[0]), (2, OLD))
        self.assertIn("FROZEN", text)
        self.assertEqual(quiet(promote.main, "anything", "2027-03-01")[0], 2)     # stays frozen
        quiet(promote.unfreeze)
        self.assertFalse(promote.frozen(promote.ledger()))
        (run.ROOT / "reports" / "challengers.csv").write_text(rows)               # same again, a fortnight later
        self.assertIn("PROMOTED", quiet(promote.main, NEW, "2027-01-17")[1])
        self.assertEqual(promote.champion()[0], NEW)
        self.assertRaises(SystemExit, promote.main, NEW, "2027-02-17")            # no second go

    def test_no_better_than_the_champion_is_kept_out(self):
        good = {m: noise(i, days=1950, bounce=0.03) for i, m in enumerate(COINS)}
        self.accepted(OLD, DIP, good)
        quiet(promote.main, OLD, "2027-01-03")
        self.accepted(NEW, DIP.replace("-0.04", "-0.041"), good)
        self.assertIn("beats the champion by a score of", quiet(promote.main, NEW, "2027-01-17")[1])
        self.assertEqual(promote.champion()[0], OLD)

    def test_bad_fills_on_paper_count_against_a_coin(self):
        good = {m: noise(i, days=1950, bounce=0.03) for i, m in enumerate(COINS)}
        self.accepted(OLD, DIP, good)
        quiet(promote.main, OLD, "2027-01-03")
        self.accepted(NEW, DIP.replace("'BTC/USD', ", ""), good)
        before = (run.ROOT / "reports" / "challengers.csv").read_text()
        self.assertIn("KEPT", quiet(promote.main, NEW, "2027-01-17")[1])          # on assumed costs, dropping BTC does not help
        (run.ROOT / "reports" / "challengers.csv").write_text(before)
        btc, rows = good["BTC/USD"], []
        for n, i in enumerate(range(1770, 1770 + 36, 3)):
            rows.append(self.trade(n, signal_day=btc["date"][i - 1], buy_day=btc["date"][i], sell_day=btc["date"][i + 2],
                                   buy_price=btc["open"][i] * (1.03 + n / 1000), sell_price=btc["open"][i + 2] * 0.97, fees_usd=0))
        self.trades(rows[:9])
        self.assertEqual(autopsy.extra_costs(autopsy.closed_trades()), {})        # nine trades prove nothing
        self.trades(rows)
        text = quiet(promote.main, NEW, "2027-01-17")[1]
        self.assertIn("PROMOTED", text)
        self.assertIn("Extra costs charged to both: BTC/USD", text)

    def test_rejected_rules_never_get_in(self):
        good = {m: noise(i, days=1950, bounce=0.03) for i, m in enumerate(COINS)}
        self.accepted(OLD, DIP, good, "[REJECTED]")
        self.assertIn("Skeptic Agent did not accept", quiet(promote.main, OLD, "2027-01-03")[1])
        self.accepted("2026-12-02-1", DIP, {m: noise(i, days=1950) for i, m in enumerate(COINS)})
        self.assertIn("failed the backtest", quiet(promote.main, "2026-12-02-1", "2027-01-03")[1])
        self.assertIsNone(promote.champion())

    def test_a_rule_changed_after_its_test_is_refused(self):
        self.accepted(OLD, DIP, {m: noise(i, days=1950, bounce=0.03) for i, m in enumerate(COINS)})
        path = run.ROOT / "rules" / f"{OLD}.py"
        path.write_text(path.read_text() + "\n# tweak\n")
        self.assertRaises(SystemExit, promote.main, OLD, "2027-01-03")

    def test_fall_and_bars(self):
        self.assertAlmostEqual(promote.deepest_fall(pd.Series([1, -2, 0.5, -1, 4.0])), 2.5)
        self.assertAlmostEqual(promote.deepest_fall(pd.Series([-1, -1.0])), 2.0)
        self.assertEqual(promote.beat_bar(1), 2.0)
        self.assertAlmostEqual(promote.beat_bar(10), 2.57, places=2)

    def test_promotion_uses_the_referees_score(self):
        frames = {m: noise(i, days=1700, bounce=0.03) for i, m in enumerate(COINS)}
        self.play(DIP, frames, OLD)
        rule, _ = run.load_rule(run.ROOT / "rules" / f"{OLD}.py")
        self.assertAlmostEqual(promote.t_stat(promote.daily(OLD)[1]), run.score(rule, run.load_prices("practice", COINS))["t"], places=6)

    # what to work on
    def test_focus_leans_to_what_wins_and_cannot_be_rerolled(self):
        row = lambda f, r: {"focus": f, "result": r, "lesson": "tight-spreads", "champion": OLD}
        rows = [row("costs", "PROMOTED")] * 3 + [row(f, "KEPT") for f in ("ideas", "entries", "exits") for _ in range(6)]
        weeks = [str(d.date()) for d in pd.date_range("2027-01-03", periods=300, freq="7D")]
        picks = [next_focus.pick(rows, w) for w in weeks]
        self.assertGreater(picks.count("costs"), 240)
        self.assertGreater(len(set(picks)), 1)
        self.assertEqual(next_focus.pick(rows, weeks[0]), next_focus.pick(rows, weeks[0]))
        fresh = [next_focus.pick([], w) for w in weeks]
        self.assertTrue(all(fresh.count(f) > 45 for f in next_focus.FOCUS))
        self.assertEqual(next_focus.skills_ready(rows), ["tight-spreads"])
        self.assertEqual(next_focus.tally([row("ideas", "PROMOTED") | {"champion": "none"}])["ideas"], (0, 0))

    def test_only_kinds_with_something_waiting_are_picked(self):
        weeks = [str(d.date()) for d in pd.date_range("2027-01-03", periods=40, freq="7D")]
        picks = lambda rows=[]: {next_focus.pick(rows, w, next_focus.choices(w, rows)) for w in weeks}
        self.assertEqual(picks(), {"none"})
        (run.ROOT / "journal" / "2026-12-20.md").write_text("## Lesson\n\nLESSON costs thin-coins: x\n")
        self.assertEqual(picks(), {"none"})                                      # no champion to change yet
        (run.ROOT / "playbook.md").write_text(PLAYBOOK.replace("None yet.", f"- {OLD}, version 0123456789ab, since 2026-12-20.", 1))
        self.assertEqual(picks(), {"costs"})
        (run.ROOT / "reports" / "skeptic" / "2026-12-09-1.md").write_text("[ACCEPTED] 2026-12-09-1\nx")
        self.assertEqual(picks(), {"costs", "ideas"})
        done = [{"lesson": "thin-coins", "date": "2026-12-27", "challenger": "2026-12-09-1", "focus": "costs", "result": "KEPT", "champion": OLD}]
        self.assertEqual(picks(done), {"none"})                                  # both tried
        (run.ROOT / "journal" / "2026-12-30.md").write_text("## Lesson\n\nLESSON costs thin-coins: again\n")
        self.assertEqual(picks(done), {"costs"})                                 # seen again, so it reopens
        (run.ROOT / "reports" / "ideas" / "2027-01-02-coach.json").write_text(json.dumps({"set_aside": [{"lesson": "thin-coins", "why": "x", "drop": True}]}))
        self.assertEqual(picks(done), {"none"})

    # the Coach's Sunday answer
    def test_sunday_answer(self):
        day = "2027-01-03"
        old = {k: "text" for k in check_challenger.TEXT} | {"id": OLD, "markets": COINS, "max_days": 2, "entry": "buy a drop", "exit": "sell after 2 days"}
        ideas = run.ROOT / "reports" / "ideas"
        (ideas / "2026-12-01.json").write_text(json.dumps({"ideas": [old]}))
        (run.ROOT / "playbook.md").write_text(PLAYBOOK.replace("None yet.", f"- {OLD}, version 0123456789ab, since 2026-12-20.", 1))
        (run.ROOT / "journal" / f"{day}.md").write_text("## Lesson\n\nLESSON exits sell-later: trades kept rising\n")
        new = old | {"id": f"{day}-c1", "challenger_of": OLD, "change": "hold 3 days", "lesson": "sell-later", "sources": [day],
                     "exit": "sell after 3 days", "max_days": 3}

        def judge(idea, **top):
            (ideas / f"{day}-coach.json").write_text(json.dumps({"date": day, "focus": "exits", "ideas": [idea] if idea else [], "set_aside": []} | top))
            return quiet(check_challenger.main, day)
        self.assertEqual(judge(new)[0], 0, judge(new)[1])
        for change, words in (({"entry": "buy a bigger drop"}, "may only change"), ({"exit": old["exit"], "max_days": 2}, "changes nothing"),
                              ({"challenger_of": "x"}, "challenger_of"), ({"lesson": "made-up"}, "not an open lesson"),
                              ({"sources": ["2020-01-01"]}, "sources should be"), ({"exit": "sell at $90"}, "one event"), ({"id": "x"}, "ID should be")):
            code, text = judge(new | change)
            self.assertEqual(code, 1)
            self.assertIn(words, text)
        self.assertIn("this week's pick", judge(new, focus="costs")[1])
        self.assertIn("neither tested nor set aside: sell-later", judge(None)[1])
        (run.ROOT / "journal" / "2027-01-02.md").write_text("## Lesson\n\nLESSON exits sell-sooner: x\n")
        self.assertIn("neither tested nor set aside: sell-sooner", judge(new)[1])
        (run.ROOT / "journal" / "2027-01-02.md").unlink()
        self.assertEqual(judge(None, set_aside=[{"lesson": "sell-later", "why": "too few trades"}])[0], 0)


for name in [n for n in dir(Referee) if n.startswith("test_")]:   # those belong to test_run.py
    setattr(Coach, name, None)
del Referee

if __name__ == "__main__":
    unittest.main()
