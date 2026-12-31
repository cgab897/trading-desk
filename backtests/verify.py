"""Second, separate check of a tested rule. Plain Python, no AI.

Run: python3 backtests/verify.py 2026-12-23-1
It shares no code with run.py on purpose: a bug in one should show up as a mismatch.
Writes reports/skeptic/<id>-checks.md. HARD checks decide on their own. Stress tests are for the
Skeptic Agent to judge. Exam prices are never printed, only totals.
"""
import csv, hashlib, random, statistics as st, sys
from collections import defaultdict
from pathlib import Path
from types import SimpleNamespace
import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
EXAM = "2026-11-01"
MEME = ("DOGE/USD", "SHIB/USD", "PEPE/USD", "BONK/USD", "WIF/USD", "TRUMP/USD")


TABLE = [line.split(",") for line in (ROOT / "data" / "costs.csv").read_text().split()[1:]]


def side_cost(market):
    if not market.endswith("/USD"):
        return 0.001
    measured = next(float(row[4]) for row in TABLE if row[0] == market) / 100
    return max(measured, 0.0125 if market in MEME else 0.0035)


def read_rule(path):
    space = {}
    exec(compile(path.read_text(), str(path), "exec"), space)
    return SimpleNamespace(enter=space["enter"], leave=space["leave"], days=space["MAX_DAYS"], markets=space["MARKETS"])


def simulate(df, rule, cost, first=0, late=0):
    """Walk forward one day at a time. Returns a list of finished trades."""
    o, c, v, day = (df[k].tolist() for k in ("open", "close", "volume", "date"))
    buy_flags = [bool(x) and x == x for x in pd.Series(rule.enter(df.copy())).tolist()]
    low, high = df["low"].tolist(), df["high"].tolist()
    trades, t = [], max(first - 1, 0)
    while t < len(df) - 1:
        if not buy_flags[t]:
            t += 1
            continue
        buy = t + 1 + late
        if buy >= len(df):
            break
        moves = [max(high[i], c[i - 1]) - min(low[i], c[i - 1]) for i in range(max(t - 13, 1), t + 1)]
        stop = o[buy] - 2 * sum(moves) / 14          # two normal daily moves, from the 14 days up to the signal
        if len(moves) < 14 or stop <= 0 or stop >= o[buy]:
            t += 1
            continue
        sell_flags = pd.Series(rule.leave(df.copy(), t)).tolist()
        sell = next((d + 1 for d in range(buy, min(buy + rule.days, len(df))) if sell_flags[d] is True or sell_flags[d] == 1),
                    buy + rule.days)
        out = next((d for d in range(buy, min(sell, len(df))) if low[d] <= stop), None)
        if out is None and sell >= len(df):
            break
        sell, got = (sell, o[sell]) if out is None else (out, min(stop, o[out]))
        coins = (1 - cost / (1 + cost)) / o[buy]          # what $1 buys after the cost
        worth, daily = 1.0, {}
        for d in range(buy, sell + 1):
            now = coins * got * (1 - cost) if d == sell else coins * c[d]
            daily[day[d]], worth = now - worth, now
        trades.append(SimpleNamespace(day=day[buy], net=worth - 1, daily=daily, held=day[buy:sell], thin=v[buy] == 0 or v[sell] == 0))
        t = sell
    return trades


def measure(book, frames, first_day=None):
    """Average net trade, and the t-stat of daily profit above the better of cash and holding."""
    total = defaultdict(float)
    for market, df in frames.items():
        part = df if first_day is None else df[df["date"] >= first_day]
        for d in part["date"]:
            total[d] += 0.0
        c, at = df["close"].tolist(), 1 if first_day is None else int((df["date"] < first_day).sum())
        moves = [c[i] / c[i - 1] - 1 for i in range(max(at, 1), len(c))]
        hold = max(0.0, sum(moves) / len(moves)) if moves else 0.0
        for trade in book[market]:
            for d, x in trade.daily.items():
                total[d] += x
            for d in trade.held:
                total[d] -= hold
    x, nets = list(total.values()), [t.net for m in book for t in book[m]]
    spread = st.stdev(x) if len(x) > 1 else 0
    return SimpleNamespace(n=len(nets), avg=st.mean(nets) * 100 if nets else 0.0, t=st.mean(x) / spread * len(x) ** 0.5 if spread else 0.0)


def future_matters(df, rule, trades, rng):
    """Replace every later price with nonsense. A clean rule makes the same decision anyway."""
    flags = pd.Series(rule.enter(df.copy())).fillna(False).tolist()
    signal = [i for i, f in enumerate(flags) if f]
    index = {d: i for i, d in enumerate(df["date"])}

    def scrambled(day):
        fake, late = df.copy(), np.arange(len(df)) > day
        for k in ("open", "high", "low", "close", "volume"):
            fake[k] = fake[k].astype(float)
            fake.loc[late, k] = fake.loc[late, k] * [rng.uniform(0.2, 5) for _ in range(late.sum())]
        return fake
    for day in rng.sample(signal, min(20, len(signal))) + rng.sample(range(len(df)), min(20, len(df))):
        if bool(pd.Series(rule.enter(scrambled(day))).fillna(False).tolist()[day]) != bool(flags[day]):
            return f"buy decision on {df['date'][day]}"
    for trade in rng.sample(trades, min(6, len(trades))):
        t = index[trade.day] - 1
        real = pd.Series(rule.leave(df.copy(), t)).fillna(False).tolist()
        for d in trade.held:
            if bool(pd.Series(rule.leave(scrambled(index[d]), t)).fillna(False).tolist()[index[d]]) != bool(real[index[d]]):
                return f"sell decision on {d}"
    return None


def close_enough(mine, theirs):
    return abs(mine - theirs) <= max(0.01 * abs(theirs), 0.011)   # 1%, or the rounding in the log


def main(idea):
    path = ROOT / "rules" / f"{idea}.py"
    with (ROOT / "reports" / "trials.csv").open() as f:
        log = list(csv.DictReader(f))
    mine = [r for r in log if r["idea"] == idea]
    if not mine or not path.exists():
        raise SystemExit(f"{idea} has no tested rule, so there is nothing to check.")
    row, hard = mine[-1], []

    def check(name, ok, detail):
        hard.append((name, ok, detail))
    version = hashlib.sha256(path.read_bytes()).hexdigest()[:12]
    check("Same rule file as the one tested", version == row["rule_hash"], f"file {version}, log {row['rule_hash']}")
    rule, rng = read_rule(path), random.Random(7)
    load = lambda part: {m: pd.read_csv(ROOT / "data" / part / (m.replace("/", "-") + ".csv")) for m in rule.markets}
    old = load("practice")
    data = ROOT / "reports" / "data_check.md"
    listed = {c[1]: (c[7], c[8]) for c in ([x.strip() for x in line.split("|")] for line in
              (data.read_text().splitlines() if data.exists() else [])) if len(c) == 10}
    prints = lambda m: tuple(hashlib.sha256((ROOT / "data" / part / (m.replace("/", "-") + ".csv")).read_bytes()).hexdigest()[:12]
                             for part in ("practice", "exam"))
    odd = [m for m in old if listed.get(m) != prints(m)]
    clean_data = data.exists() and "- Errors: 0" in data.read_text() and not odd
    check("Prices are the ones that passed the data check", clean_data, "every price file matches its fingerprint" if clean_data
          else f"run data/download.py and data/check.py. Does not match: {', '.join(odd) or 'the check has errors'}")
    book = {m: simulate(df, rule, side_cost(m)) for m, df in old.items()}
    base = measure(book, old)
    check("Practice result can be reproduced within 1%",
          row["trades"] != "" and base.n == int(row["trades"]) and close_enough(base.avg, float(row["avg_net_pct"] or 0)) and close_enough(base.t, float(row["t"])),
          f"mine: {base.n} trades, {base.avg:+.2f}%, score {base.t:.2f}. Log: {row['trades']} trades, {row['avg_net_pct']}%, score {row['t']}")
    tries = len({r["rule_hash"] for r in log})
    bar = max(3.0, st.NormalDist().inv_cdf(0.95 ** (1 / tries)))
    check("Beats today's luck bar on 100+ trades", base.t > bar and base.n >= 100, f"score {base.t:.2f}, bar {bar:.2f} with {tries} different rule(s) tried, {base.n} trades")
    leak = next((f"{m}, {x}" for m, df in old.items() if (x := future_matters(df, rule, book[m], rng))), None)
    check("Ignores the future when later prices are scrambled", leak is None, leak or "no decision changed")
    seen = {r["rule_hash"] for r in mine if r["exam_trades"]}
    check("Not tuned on the exam", len(seen) <= 1, f"{len(seen)} version(s) of this idea have seen the exam")
    clean = "The exam was not opened."
    if row["exam_trades"]:
        new = load("exam")
        both = {m: pd.concat([old[m], new[m]], ignore_index=True) for m in old}
        after = {m: simulate(df, rule, side_cost(m), int((df["date"] < EXAM).sum())) for m, df in both.items()}
        exam = measure(after, both, EXAM)
        fresh = sum(t.day > idea[:10] for m in after for t in after[m])
        clean = f"Exam trades that started after the idea was written ({idea[:10]}): {fresh} of {exam.n}."
        grown = max(df["date"].max() for df in both.values()) != row["data_through"]
        same = exam.n == int(row["exam_trades"]) and close_enough(exam.avg, float(row["exam_avg_net_pct"] or 0))
        check("Exam result can be reproduced and makes money", (same or grown) and exam.n >= 10 and exam.avg > 0,
              f"mine: {exam.n} trades, {exam.avg:+.2f}%. Log: {row['exam_trades']} trades, {row['exam_avg_net_pct']}%"
              + (". The exam has new days since the test" if grown else ""))
    else:
        check("Exam passed", False, "the exam was never opened for this rule")

    keep = lambda test: {m: [t for t in book[m] if test(m, t)] for m in book}
    by = lambda key: max(groups, key=groups.get) if (groups := {k: sum(t.net for m in book for t in book[m] if key(m, t) == k)
                                                                for k in {key(m, t) for m in book for t in book[m]}}) else None
    market, year, days = by(lambda m, t: m), by(lambda m, t: t.day[:4]), defaultdict(float)
    for m in book:
        for t in book[m]:
            days[t.day] += t.net
    top = sorted(days, key=days.get)[-3:]
    stress = [("As tested", base),
              ("Costs doubled", measure({m: simulate(df, rule, 2 * side_cost(m)) for m, df in old.items()}, old)),
              ("Bought one day late", measure({m: simulate(df, rule, side_cost(m), late=1) for m, df in old.items()}, old)),
              ("Without days nobody traded", measure(keep(lambda m, t: not t.thin), old)),
              (f"Without its best market ({market})", measure(keep(lambda m, t: m != market), old)),
              (f"Without its best year ({year})", measure(keep(lambda m, t: t.day[:4] != year), old)),
              (f"Without its 3 best days ({', '.join(sorted(top))})", measure(keep(lambda m, t: t.day not in top), old))]
    ok = all(h[1] for h in hard)
    lines = [f"# Checks on {idea}", "", f"HARD CHECKS: {'PASS' if ok else 'FAIL'}", "", "| Hard check | Result | Detail |", "|---|---|---|"]
    lines += [f"| {n} | {'pass' if good else 'FAIL'} | {d} |" for n, good, d in hard]
    lines += ["", "| Stress test, practice only | Trades | Average after costs | Score |", "|---|---|---|---|"]
    lines += [f"| {n} | {s.n} | {s.avg:+.2f}% | {s.t:.2f} |" for n, s in stress]
    years = sorted({t.day[:4] for m in book for t in book[m]})
    lines += ["", "| Year | Trades | Average after costs |", "|---|---|---|"]
    for y in years:
        nets = [t.net for m in book for t in book[m] if t.day[:4] == y]
        lines.append(f"| {y} | {len(nets)} | {st.mean(nets) * 100:+.2f}% |")
    lines += ["", clean]
    lines += ["", f"Trades started on {len(days)} different days. Verdict in the log: {row['verdict']} (row {row['row']})."]
    out = ROOT / "reports" / "skeptic" / f"{idea}-checks.md"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text("\n".join(lines) + "\n")
    print("\n".join(lines))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1]))
